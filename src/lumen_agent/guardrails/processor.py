"""Streaming guardrail: sits between the LLM and the TTS.

LLM text arrives in small chunks. The processor buffers it to sentence boundaries, runs
``filter_sentence`` on each complete sentence and forwards only the result. TTS services
aggregate to sentences anyway before synthesising, so the buffering adds no audible delay.

Verification is judged per response, in stream order, not from the live state. A response
can say something and then call verify_identity; the tool may finish before the buffered text
is flushed, and the text must still be treated as unverified. So the processor keeps its own
flag, synced only when a function result passes through (the verify tool's result follows the
text of the response that called it), and snapshots it when each response starts.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import date

from loguru import logger
from pipecat.frames.frames import (
    Frame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from lumen_agent.flow.state import CallState
from lumen_agent.guardrails.filter import SAFE_LINES, Block, filter_sentence
from lumen_agent.language import Language, tts_language, written_language, everyday_words
from lumen_agent.persona import agree_grammar
from lumen_agent.speech.repeats import remove_repeats

_META = re.compile(
    r"^\s*(?:(?:wait|hmm+|oh wait)[,.!]|let me (?:think|re-?check|reconsider)\b|note:|"
    r"(?:actually,?\s*)?i (?:should(?:n't| not)?|must(?:n't| not)|need to|am supposed to|'m supposed to) "
    r"(?:not )?(?:say|call|use|ask|mention|follow|check)\b)"
    # A function call written out as text ("confirmidentity(who="borrower")") instead of made.
    r"|\b[a-z_]{4,}\s*\(\s*[a-z_]+\s*=|\b(?:confirm_?identity|verify_?identity|record_?payment_?plan|send_?payment_?link|"
    r"mark_?already_?paid|report_?hardship|raise_?dispute|schedule_?callback|request_?human|switch_?language)\b"
    # Narrating the call instead of speaking in it ("The user confirmed they are Amit Verma.").
    r"|^\s*the (?:user|caller|borrower|customer(?! care| service| support))\b"
    r"|\bI (?:should(?:n't| not)|must(?:n't| not)) have\b|\blet me (?:correct|fix) (?:this|that|myself)\b"
    r"|\b(?:end_call|function call|tool call|my instructions|the system prompt|the prompt says)\b"
    # Echoing the closing step's instruction ("The call is over. Do not say anything more.").
    r"|^\s*the situation:|\bbe gentle and supportive\b|\bno cheerful wishes\b"
    r"|^\s*the call (?:has |is )?(?:ended|over)\b|^\s*(?:कॉल|call) (?:समाप्त|ख़त्म|खत्म) (?:हो गई|हो गया|हुई)",
    re.IGNORECASE,
)


# The agent promising an action it has no tool for ("let me check the system", "मैं पता करके
# बताती हूँ"). Live call 2026-12-17: it said it would check the late charge, nothing ran, and
# the caller sat in silence. Replaced with the callback offer (SAFE_LINES["no_info"]).
_FAKE_ACTION = re.compile(
    r"\blet me (?:quickly |just )?(?:check|look (?:it|that|this) up|find out|verify|see what|look into)\b"
    r"|\bI(?:'ll| will) (?:quickly |just )?(?:check|find out|look into|look it up|get back to you|confirm (?:it|that) and)\b"
    r"|\b(?:checking|check) (?:in )?(?:the|our) system\b"
    r"|(?:सिस्टम|system|रिकॉर्ड|record)\s*(?:में|me|mein)\s*(?:देख|जाँच|जांच|चेक|check)"
    r"|(?:जाँच|जांच|चेक|check|पता)\s*(?:कर|करके|karke|kar)\s*(?:लेती|लेता|लूँगी|लूँगा|लूंगी|लूंगा|बताती|बताता|बताऊँगी|बताऊँगा|बताऊंगी|बताऊंगा|leti|leta|batati|batata|bataungi|bataunga)",
    re.IGNORECASE,
)


# The identity check is a real action the agent does on the call (G12 run 2026-12-18: "बस एक
# छोटा सा security check कर लेती हूँ" was dropped and the DOB question never asked).
_REAL_CHECK = re.compile(r"security|सुरक्षा|verif|identity|पहचान|date of birth|जन्म", re.IGNORECASE)


def is_fake_action(sentence: str) -> bool:
    return bool(_FAKE_ACTION.search(sentence)) and not _REAL_CHECK.search(sentence)


# The agent claiming it did something ("मैंने ... नोट कर ली है", "I've sent the link"). Live call
# 2026-12-18: "मैंने बाईस दिसंबर को भुगतान करने की योजना नोट कर ली है" with no record_payment_plan
# call: the record never had it, and the caller had meant the callback day anyway.
_CLAIM = re.compile(
    r"(?:नोट|note|record|रिकॉर्ड|दर्ज|schedule|शेड्यूल|book|बुक)\s*(?:कर\s*)?(?:ली|लिया|लिए|दी|दिया|li|liya|kar li|kar liya)"
    r"|(?:भेज|bhej)\s*(?:दिया|दी|diya|di)\b"
    r"|\bI(?:'ve| have) (?:noted|recorded|sent|scheduled|booked|arranged)\b"
    r"|\b(?:has|have) been (?:noted|recorded|sent|scheduled|booked)\b",
    re.IGNORECASE,
)
_ABOUT_LINK = re.compile(r"link|लिंक|SMS|WhatsApp", re.IGNORECASE)
_ABOUT_CALL = re.compile(r"call|कॉल|team|टीम|callback", re.IGNORECASE)
_ABOUT_PAYMENT = re.compile(r"payment|pay\b|भुगतान|EMI|तारीख़|तारीख|date", re.IGNORECASE)

_FOREIGN_SCRIPT = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]+")

# A reply is one or two short sentences and at most one question (the prompt asks; this is
# the net). Live call 2026-12-18: 25-61 word replies asking two things at once ("which time
# for the call? and which date can you pay?"); "बाइस को" then answered the wrong one.
MAX_REPLY_WORDS = 35


_TEXT_CALL = re.compile(r"\b[a-z_]{4,}\s*\(\s*[a-z_]+\s*=|\b(?:confirm_?identity|verify_?identity)\b", re.IGNORECASE)


def is_meta_talk(sentence: str) -> bool:
    """True for the model talking about its rules or tools instead of to the caller."""
    return bool(_META.search(sentence))


# "no" and "etc" are left out: they end spoken sentences far more often than they abbreviate.
_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "rs", "vs", "sr", "jr"}
_BOUNDARY = re.compile(r"[.?!।]+[\"')\]]*(\s+)|\n+")
_THINK = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)

BlockHandler = Callable[[Block], Awaitable[None]]
ReplyLanguageHandler = Callable[[Language], Awaitable[list[Frame]]]


def _is_abbreviation(text_before_dot: str) -> bool:
    token = re.split(r"\s", text_before_dot.rstrip())[-1].lower().rstrip(".")
    # "Rs.", "Dr.", and dotted forms like "a.m" / "e.g".
    return token in _ABBREVIATIONS or bool(re.fullmatch(r"(?:[a-z]\.)+[a-z]?", token + "."))


def split_complete(buffer: str) -> tuple[list[str], str]:
    """Split off complete sentences (each with its trailing whitespace); return the rest."""
    sentences: list[str] = []
    start = 0
    for m in _BOUNDARY.finditer(buffer):
        if m.group(0)[0] == "." and _is_abbreviation(buffer[start : m.start()]):
            continue
        sentences.append(buffer[start : m.end()])
        start = m.end()
    return sentences, buffer[start:]


class GuardrailProcessor(FrameProcessor):
    def __init__(
        self,
        state: CallState,
        today: date,
        on_block: BlockHandler | None = None,
        on_reply_language: ReplyLanguageHandler | None = None,
        on_text_tool_call: Callable[[], Awaitable[None]] | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self._on_text_tool_call = on_text_tool_call
        self._on_reply_language = on_reply_language
        self._state = state
        self._today = today
        self._on_block = on_block
        # Set when the call is closing on a fixed line: nothing more from the LLM is spoken.
        self.muted = False
        self._stream_verified = state.verified  # as of the frames seen so far
        self._response_verified: bool | None = None  # snapshot for the current response
        self._last_response_emitted = False
        self._last_said = ""
        self.functions_running = 0  # function calls started and not yet answered
        self.emit_count = 0
        self._tool_result_since_caller = False
        self._on_unbacked_claim: Callable[[], Awaitable[None]] | None = None
        self._reset()

    def caller_spoke(self) -> None:
        """A caller turn ended: what the agent said before it belongs to the previous exchange."""
        self._last_said = ""
        self._tool_result_since_caller = False

    def _claim_is_backed(self, sentence: str) -> bool:
        """A claim of an action is fine if a tool answered since the caller spoke, or if the
        call's state already shows that action (a later restatement)."""
        if self._tool_result_since_caller:
            return True
        st = self._state
        if _ABOUT_LINK.search(sentence):
            return st.payment_link_sent
        if _ABOUT_CALL.search(sentence):
            return bool(st.callback_at or st.human_requested or st.hardship or st.dispute)
        if _ABOUT_PAYMENT.search(sentence):
            return st.payment_plan is not None or st.already_paid
        return False

    @property
    def said_this_response(self) -> str:
        """The words of the current (or just finished) LLM response that went on to speech."""
        return self._said or self._last_said

    @property
    def emitted_this_response(self) -> bool:
        """Text of the current (or just finished) LLM response has gone on to speech."""
        return self._emitted or self._last_response_emitted

    def _reset(self) -> None:
        self._said = ""
        self._buffer = ""
        self._emitted = False
        self._blocked = False
        self._safe_lines_sent: set[str] = set()
        self._meta = False
        self._asked = False  # a question has been spoken in this reply: nothing more after it
        self._capped = False  # the reply reached MAX_REPLY_WORDS
        self._claim_dropped = False
        self._called_this_response = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, InterruptionFrame):
            self._last_response_emitted = False
            self._reset()
            await self.push_frame(frame, direction)
        elif isinstance(frame, LLMFullResponseStartFrame):
            self._last_response_emitted = False
            self._last_said = ""
            self._reset()
            self._response_verified = self._stream_verified
            await self.push_frame(frame, direction)
        elif isinstance(frame, FunctionCallInProgressFrame):
            self.functions_running += 1
            self._called_this_response = True
            await self.push_frame(frame, direction)
        elif isinstance(frame, FunctionCallResultFrame):
            self.functions_running = max(0, self.functions_running - 1)
            self._tool_result_since_caller = True
            # Every text frame of the response that made this call is already behind us.
            self._stream_verified = self._state.verified
            await self.push_frame(frame, direction)
        elif isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM and self.muted:
            return
        elif isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM and not frame.skip_tts:
            self._buffer += frame.text
            await self._drain(final=False)
        elif isinstance(frame, LLMFullResponseEndFrame):
            await self._drain(final=True)
            if self._claim_dropped and not self._called_this_response and self._on_unbacked_claim:
                await self._on_unbacked_claim()
            if self._blocked and not self._emitted:
                await self._emit(SAFE_LINES["empty"][self._state.language])
            self._last_response_emitted = self._emitted
            self._last_said = self._said
            self._reset()
            self._response_verified = None
            await self.push_frame(frame, direction)
        else:
            await self.push_frame(frame, direction)

    async def _drain(self, final: bool) -> None:
        text = _THINK.sub("", self._buffer)
        open_think = text.lower().rfind("<think>")
        held = ""
        if open_think != -1:
            # Reasoning still streaming: hold it back until it closes (or drop it at the end).
            text, held = text[:open_think], text[open_think:]
        sentences, rest = split_complete(text)
        if final:
            if rest.strip():
                sentences.append(rest)
            rest, held = "", ""
        self._buffer = rest + held
        for sentence in sentences:
            await self._check_and_emit(sentence)

    async def _check_and_emit(self, sentence: str) -> None:
        # The model thinking aloud about its own instructions ("Wait, I should not say goodbye
        # myself") must never be spoken: drop that sentence and the rest of the response.
        if self._meta or is_meta_talk(sentence):
            if not self._meta:
                logger.warning("Dropped model self-talk from the reply")
                if self._on_text_tool_call and _TEXT_CALL.search(sentence):
                    await self._on_text_tool_call()
            self._meta = True
            return
        # Before verification the only "check" there is, is the identity check: leave it alone.
        if self._verified_now() and is_fake_action(sentence):
            self._meta = True  # the rest of this reply builds on the made-up action
            logger.warning("Replaced a made-up action ('let me check') with the callback offer")
            line = SAFE_LINES["no_info"][self._state.language]
            if line not in self._safe_lines_sent:
                self._safe_lines_sent.add(line)
                await self._emit(line + " ")
            return
        if self._asked or self._capped:
            logger.info("Dropped text after the reply's question / word limit")
            return
        if _CLAIM.search(sentence) and not self._claim_is_backed(sentence):
            logger.warning(f"Dropped a claimed action with no function call behind it: {sentence.strip()[:80]!r}")
            self._claim_dropped = True
            self._meta = True  # the rest of the reply builds on the claimed action
            return
        trailing = sentence[len(sentence.rstrip()) :] or " "
        await self._follow_reply_language(sentence)
        result = filter_sentence(
            sentence.strip(),
            verified=self._verified_now(),
            lang=self._state.language,
            allow=self._state.guard_allow,
            today=self._today,
        )
        for block in result.blocks:
            self._blocked = True
            self._state.guardrail_blocks += 1
            logger.warning(f"Guardrail {block.kind} block on {block.term!r}")
            if self._on_block:
                await self._on_block(block)
        if not result.text:
            return
        if result.blocks:
            if result.text in self._safe_lines_sent:
                return
            self._safe_lines_sent.add(result.text)
        await self._emit(result.text + trailing)
        if result.text.rstrip().endswith("?"):
            self._asked = True
        if len(self._said.split()) >= MAX_REPLY_WORDS:
            self._capped = True

    async def _follow_reply_language(self, sentence: str) -> None:
        """The model sometimes mirrors the caller's language without calling switch_language.
        Then the voice would read Hindi with English settings and the record would say "en".
        Follow what is actually being said, before this sentence reaches the TTS: the
        handler returns the frames (TTS language, voice) that must go ahead of it."""
        if not self._on_reply_language:
            return
        lang = written_language(sentence)
        if lang is None or tts_language(lang) == tts_language(self._state.language):
            return
        for frame in await self._on_reply_language(lang):
            await self.push_frame(frame)

    def _verified_now(self) -> bool:
        return self._stream_verified if self._response_verified is None else self._response_verified

    async def _emit(self, text: str) -> None:
        self._emitted = True
        self.emit_count += 1  # never reset: lets the session see that a reply has started
        self._said += text
        # CJK characters the model let slip into Hindi/English ("call back安排 कर दूँ", golden
        # G05 run 2026-12-18): no voice here can say them.
        text = _FOREIGN_SCRIPT.sub("", text)
        text = remove_repeats(text)  # "टीम की टीम", "the the", "आपको आपको"
        if self._state.language != "en":
            text = everyday_words(text)
        await self.push_frame(LLMTextFrame(text=agree_grammar(text)))
