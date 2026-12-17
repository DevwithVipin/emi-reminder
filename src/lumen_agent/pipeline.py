"""One call = one CallSession: the Pipecat pipeline, the flow, and the call record.

    input ─▶ [STT] ─▶ user aggregator ─▶ LLM (failover) ─▶ guardrail ─▶ TTS (failover)
          ─▶ output ─▶ [recorder] ─▶ assistant aggregator

The same session runs a voice call (WebRTC in and out, Deepgram STT, real TTS) and an eval
call (text in, a text-only TTS stand-in out), so evals exercise the real flow, prompts,
tools and guardrail.
"""

from __future__ import annotations

import asyncio
import re
import time
import wave
from collections.abc import Awaitable, Callable
from datetime import date

from loguru import logger
from pipecat.flows import FlowManager, NodeEntered
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    EndFrame,
    Frame,
    LLMContextFrame,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    ManuallySwitchServiceFrame,
    STTUpdateSettingsFrame,
    TTSSpeakFrame,
    TTSUpdateSettingsFrame,
    UserSpeakingFrame,
    UserStartedSpeakingFrame,
    ProposedUserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.settings import TTSSettings
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from lumen_agent.config import RUNS_DIR, Settings, now
from lumen_agent.data import Borrower
from lumen_agent.flow.nodes import CallFlow
from lumen_agent.flow.phrases import phrase
from lumen_agent.intent import after_goodbye as after_goodbye_intent, heuristic as caller_intent, is_plain_yes
from lumen_agent.flow.state import CallState, OutcomeRecord
from lumen_agent.guardrails.processor import GuardrailProcessor
from lumen_agent.language import Language, caller_message_language, language_from_last_two, written_language
from lumen_agent.speech.numbers import relative_day_offset
from lumen_agent.notes import summarize
from lumen_agent.speech.numbers import sounds_like_a_date_or_number
from lumen_agent.persona import current_persona, use_persona
from lumen_agent.services.registry import STTChoice, TTSBundle, _pipecat_language, bench_key, build_llm, flux_settings_delta
from lumen_agent.store import OutcomeStore, Turn
from lumen_agent.tools.payment_link import MockPaymentLinkService

UIEvent = Callable[[str, dict], Awaitable[None]]
TERMINAL_NODES = {"closing", "wrong_number", "close_unverified", "idle_close", "technical_failure"}
# Caller turns in `verify` without passing it, after which the model is told to stop asking
# the same way (and, later, to wrap up) instead of looping on the same request.
VERIFY_NUDGE_AT = 3
VERIFY_WRAP_UP_AT = 5
# Caller sound this recent (seconds) means they're talking or about to: no "are you there?".
RECENT_VOICE_S = 2.0
# After the goodbye has finished playing, how long the caller has to speak up before the call
# hangs up. Speaking (or interrupting the goodbye) brings the conversation back instead.
GOODBYE_GRACE_S = 2.0

# Words that only say goodbye or acknowledge it. A caller reply made only of these, after the
# agent has said goodbye, ends the call without another goodbye (a live call looped:
# goodbye, "thank you", goodbye, "goodbye", check-in).
_FAREWELL_WORDS = set(
    "ok okay okk alright fine sure yes yeah yep haan ha han ji jee thank thanks thankyou you so much "
    "bye goodbye good take care same to too have a nice day night theek thik hai dhanyavaad dhanyawad "
    "shukriya namaste alvida chalo chaliye accha acha achha "
    "ठीक है जी हाँ हां हा धन्यवाद शुक्रिया नमस्ते अलविदा बाय गुडबाय ओके थैंक यू थैंक्यू अच्छा चलिए चलो आपको भी".split()
)


# Speaking rate of the TTS voices, measured on calls (words per second). Used to estimate how much
# of an interrupted reply was heard when the TTS gives no word timestamps (Sarvam, Deepgram).
WORDS_PER_S = {"latin": 2.7, "devanagari": 2.4}
# TTS services that report word timestamps: Pipecat already keeps only the words played.
WORD_TIMESTAMP_TTS = {"cartesia", "elevenlabs"}


def heard_part(text: str, played_s: float) -> str:
    """The start of `text` a caller heard in `played_s` seconds of audio ("" if none, the
    whole text if nearly all of it). An interrupted reply must not stay in the model's
    context in full: it then believes it said things the caller never heard."""
    words = text.split()
    if not words:
        return text
    deva = sum(any("\u0900" <= ch <= "\u097f" for ch in w) for w in words) > len(words) / 2
    n = int(played_s * WORDS_PER_S["devanagari" if deva else "latin"])
    if n >= len(words) - 1:
        return text
    return " ".join(words[:n]) + ("…" if n else "")


def replace_assistant_message(context, full: str, heard: str) -> bool:
    """Swap the latest assistant message equal to `full` for `heard`; True if found."""
    messages = list(context.get_messages())
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        content = m.get("content")
        flat = content if isinstance(content, str) else " ".join(
            p.get("text", "") for p in (content or []) if isinstance(p, dict)
        )
        if flat.strip() == full.strip():
            messages[i] = {**m, "content": heard}
            context.set_messages(messages)
            return True
    return False


def is_farewell(text: str) -> bool:
    """True if the caller only said goodbye / thanks / ok (in English, Hindi or Hinglish)."""
    import re as _re

    words = _re.findall(r"[a-z]+|[\u0900-\u0963\u0966-\u097F]+", text.lower())
    return 0 < len(words) <= 10 and all(w in _FAREWELL_WORDS for w in words)


_AGENT_FAREWELL = re.compile(
    r"धन्यवाद|शुक्रिया|नमस्ते|नमस्कार|अलविदा|दिन (?:शुभ|अच्छा) (?:हो|रहे)|ख़्याल रखिए|ख्याल रखिए|ध्यान रखिए|"
    r"\bthank you\b|\bthanks\b|\bgood ?bye\b|\bbye\b|have a (?:good|nice|great) (?:day|evening)|take care|"
    r"\bdhanyavaad\b|\bshukriya\b",
    re.IGNORECASE,
)
def prompts_language_name(lang: Language) -> str:
    return {"en": "English", "hi": "Hindi", "hinglish": "Hinglish"}[lang]


_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


def is_agent_goodbye(reply: str) -> bool:
    """The agent's reply ends the conversation: its last sentence thanks the caller or says
    goodbye, and it asks nothing. Live calls 2026-12-18: the model said "...धन्यवाद।" / "...धन्यवाद,
    आपका दिन अच्छा रहे।" without calling end_call, and the call ran on into check-ins."""
    reply = (reply or "").strip()
    if not reply or "?" in reply:
        return False
    last = _SENTENCE_END.split(reply)[-1]
    return bool(_AGENT_FAREWELL.search(last))


class VoiceActivity(FrameProcessor):
    """Watches the VAD and bot-speaking frames the aggregators broadcast, so silence handling
    knows when the caller is making sounds that haven't become a turn yet (an "um", a
    half-started word), and when the agent is talking."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.caller_speaking = False
        self.bot_speaking = False
        self.last_voice = 0.0
        self._bot_since: float | None = None
        self._played_s = 0.0
        # While set, the caller's finished turn is held back from the LLM until the code has
        # decided what to do with it (after the goodbye: answer, or end the call).
        self.hold = False
        self._held: Frame | None = None
        self._pass_next = False
        self._armed = False  # a caller turn began: its context frame is the one to hold
        self._discard = False
        self._skip_next = False
        # Called when a caller turn goes on to the LLM, and when the agent starts speaking:
        # the session uses them to cover a slow reply with a short holding line.
        self.on_turn_to_llm = None
        self.on_bot_started = None
        self.before_llm = None  # async (context) -> None, awaited before a caller turn reaches the LLM

    async def release(self) -> None:
        """Let the held turn through to the LLM. Holding stays on: the next turn is judged too."""
        frame, self._held = self._held, None
        if frame is not None:
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)
        else:
            self._pass_next = True  # judged before its frame arrived: let it through when it does

    def drop_held(self, ending: bool = True) -> None:
        """Discard the held turn; when the call is ending, also any caller turn still on its way."""
        had_frame = self._held is not None
        self._held, self._pass_next = None, False
        if ending:
            self._discard = True
        else:
            self._skip_next = not had_frame  # judged before its frame arrived: drop it then

    def take_played_s(self) -> float:
        """Seconds of agent audio played since the last call (the current reply, so far)."""
        played = self._played_s
        if self._bot_since is not None:
            now = time.monotonic()
            played += now - self._bot_since
            self._bot_since = now
        self._played_s = 0.0
        return played

    def caller_recently_heard(self, within_s: float = RECENT_VOICE_S) -> bool:
        return self.caller_speaking or time.monotonic() - self.last_voice < within_s

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, (UserStartedSpeakingFrame, ProposedUserStartedSpeakingFrame)) and self.hold:
            self._armed = True
        elif isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM and self._armed:
            # Only the caller's turn is held; frames the code or Flows send (e.g. the goodbye
            # itself) pass.
            self._armed = False
            if self._discard:
                return
            if self._skip_next:
                self._skip_next = False
                return
            if self._pass_next:
                self._pass_next = False
            else:
                self._held = frame
                return
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            if self.before_llm:
                await self.before_llm(frame.context)
            if self.on_turn_to_llm:
                self.on_turn_to_llm()
        if isinstance(frame, (VADUserStartedSpeakingFrame, UserSpeakingFrame)):
            self.caller_speaking = True
            self.last_voice = time.monotonic()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self.caller_speaking = False
            self.last_voice = time.monotonic()
        elif isinstance(frame, BotStartedSpeakingFrame):
            if self.on_bot_started:
                self.on_bot_started()
            self.bot_speaking = True
            self._bot_since = time.monotonic()
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_speaking = False
            if self._bot_since is not None:
                self._played_s += time.monotonic() - self._bot_since
                self._bot_since = None
        await self.push_frame(frame, direction)


class CallSession:
    def __init__(
        self,
        *,
        borrower: Borrower,
        settings: Settings,
        today: date,
        input_processor: FrameProcessor,
        output_processor: FrameProcessor,
        turn_strategies: UserTurnStrategies,
        tts: TTSBundle | FrameProcessor | None = None,
        stt: STTChoice | None = None,
        vad_analyzer=None,
        transport=None,
        llm=None,
        payment_links: MockPaymentLinkService | None = None,
        store: OutcomeStore | None = None,
        on_ui_event: UIEvent | None = None,
        record_audio: bool = False,
        write_notes: bool = True,
        enable_idle: bool = True,
        now_fn=now,
    ):
        self.settings = settings
        self.today = today
        self.store = store
        self.on_ui_event = on_ui_event
        self.write_notes = write_notes
        self.state = CallState(borrower=borrower)
        self.turns: list[Turn] = []
        self.record: OutcomeRecord | None = None
        self.finished = asyncio.Event()
        self._t0 = time.monotonic()
        self._closing = False
        self._goodbye_pending = False  # in the closing node, waiting for the goodbye to play
        self._goodbye_said = False  # a goodbye has been spoken; don't say another one
        # True while the last thing the caller heard was the whole goodbye (nothing said since).
        self._goodbye_heard_last = False
        self._goodbye_played = False  # the current goodbye finished playing, uninterrupted
        self._last_agent_text = ""
        self._text_call_retries = 0
        self._end_reason_at_goodbye = None
        self._node_before_closing: str | None = None
        self._last_node: str | None = None
        self._goodbye_task: asyncio.Task | None = None
        self._finalized = False
        self._idle_checked = False
        self._idle_task: asyncio.Task | None = None
        self._checkins = 0
        self._verify_turns = 0
        self._cut_off = False  # the agent was interrupted and the caller hasn't said anything yet
        self._errors = {"llm": 0, "tts": 0, "stt": 0}
        self._audio: tuple[bytes, int, int] | None = None
        self._pending_latency: int | None = None

        self.stt = stt
        self.tts_bundle = tts if isinstance(tts, TTSBundle) else None
        # The persona (name, gender, grammar) comes from the voice that will speak, and is
        # injected into every prompt of this call.
        # Asha (female) by default. Fixed for the whole call: set once here, never changed by a
        # language switch, an LLM or TTS failover.
        self.persona = use_persona(current_persona())
        tts_processor = tts.switcher if isinstance(tts, TTSBundle) else tts  # None in text mode
        self._own_llm = llm is None  # built here from the provider chain (not a test's scripted LLM)
        if llm is None:
            llm, self.llm_names = build_llm(settings)
        else:
            self.llm_names = [type(llm).__name__]
        self.llm = llm

        self.payment_links = payment_links or MockPaymentLinkService(
            settings.payment_link_latency_range, settings.payment_link_failure_rate
        )
        self.flow = CallFlow(
            self.state,
            today,
            self.payment_links,
            now_fn=now_fn,
            on_language_change=self._on_language_change,
            on_event=self._ui,
            spoke_this_response=lambda: self.guardrail.emitted_this_response,
            said_this_response=lambda: self.guardrail.said_this_response,
        )

        self.context = LLMContext()
        self.aggregators = LLMContextAggregatorPair(
            self.context,
            user_params=LLMUserAggregatorParams(
                user_turn_strategies=turn_strategies,
                vad_analyzer=vad_analyzer,
                user_idle_timeout=settings.idle_checkin_s if enable_idle else 0,
            ),
        )
        self._refresh_node = False
        self.guardrail = GuardrailProcessor(
            self.state, today, on_block=self._on_guardrail_block, on_reply_language=self._on_reply_language,
            on_text_tool_call=self._on_text_tool_call,
        )

        self.recorder = None
        if record_audio:
            from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor

            self.recorder = AudioBufferProcessor(num_channels=2)

            @self.recorder.event_handler("on_audio_data")
            async def on_audio_data(_, audio, sample_rate, num_channels):
                self._audio = (audio, sample_rate, num_channels)

        processors = [input_processor]
        if stt:
            processors.append(stt.service)
        self.guardrail._on_unbacked_claim = self._on_unbacked_claim
        self.voice = VoiceActivity()
        self._thinking_task: asyncio.Task | None = None
        self._caller_langs: list[Language] = []  # language of each caller message that showed one
        self._lang_seen_msgs = 0  # caller messages already classified
        self.voice.before_llm = self._follow_caller_language
        self._own_line_starting = False
        if self.tts_bundle is not None and settings.thinking_filler_s > 0:  # voice calls only
            self.voice.on_turn_to_llm = self._start_thinking_timer
            self.voice.on_bot_started = self._on_bot_started
        processors += [self.aggregators.user(), self.voice, self.llm, self.guardrail]
        if tts_processor is not None:
            processors.append(tts_processor)
        processors.append(output_processor)
        if self.recorder:
            processors.append(self.recorder)
        processors.append(self.aggregators.assistant())

        self.latency = UserBotLatencyObserver()
        self.worker = PipelineWorker(
            Pipeline(processors),
            params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
            observers=[self.latency],
            idle_timeout_secs=300,
            # The browser client is not an RTVI client; UI events go over our own messages.
            enable_rtvi=False,
        )
        self.flow_manager = FlowManager(
            llm=self.llm,
            context_aggregator=self.aggregators,
            worker=self.worker,
            transport=transport,
            global_functions=self.flow.global_functions(),
        )
        self._llm_services = set(getattr(self.llm, "services", [self.llm])) | {self.llm}
        self._tts_services = (
            set(getattr(tts_processor, "services", [tts_processor])) | {tts_processor} if tts_processor is not None else set()
        )
        self._wire_events()

    # --- lifecycle -----------------------------------------------------------------------

    async def run(self) -> None:
        """Run the pipeline until the call ends (returns after finalize)."""
        from pipecat.workers.runner import WorkerRunner

        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(self.worker)
        await runner.run()

    async def start(self) -> None:
        """Begin the call: greet in the borrower's preferred language."""
        self._t0 = time.monotonic()
        if self.recorder:
            await self.recorder.start_recording()
        if self._own_llm:
            self._warm_up_task = asyncio.create_task(self._warm_up_llm())
        await self.flow_manager.initialize(self.flow.initial_node())
        await self._ui("call_started", {"call_id": self.state.call_id, "borrower_id": self.state.borrower.borrower_id, "llm": self.llm_names})

    async def _warm_up_llm(self) -> None:
        """Open the connection to the LLM provider while the greeting plays, so the first reply
        doesn't pay for it (measured 0.1-0.2 s). Listing models uses no request quota."""
        service = getattr(getattr(self.llm, "strategy", None), "active_service", self.llm)
        client = getattr(service, "_client", None)
        if client is None or not hasattr(client, "models"):
            return
        try:
            await asyncio.wait_for(client.models.list(), timeout=3)
        except Exception as e:
            logger.debug(f"LLM warm-up skipped: {e!r}")

    async def hang_up(self) -> None:
        """The caller hung up (browser closed or call ended from the client)."""
        if self.state.end_reason is None:
            self.state.end_reason = "call_dropped"
        await self.worker.cancel(reason="caller hung up")

    async def finalize(self) -> OutcomeRecord:
        if self._finalized and self.record:
            return self.record
        self._finalized = True
        if self._idle_task:
            self._idle_task.cancel()
        s = self.state
        if s.end_reason is None:
            s.end_reason = "call_dropped" if not self._closing else "completed"
        s.ended_at = now()
        record = s.to_outcome()
        if self.write_notes:
            try:
                s.llm_notes = await summarize(self.settings, record, self.turns)
            except Exception as e:  # notes are best effort
                logger.warning(f"Notes failed: {e!r}")
            record = s.to_outcome()
        self.record = record
        logger.info("Call outcome:\n" + record.model_dump_json(indent=2))
        if self.store:
            await asyncio.to_thread(self.store.save, record, self.turns, self.flow.tool_calls)
        if self._audio:
            await asyncio.to_thread(self._write_wav, *self._audio)
        await self._ui("outcome", record.model_dump(mode="json"))
        self.finished.set()
        return record

    def _write_wav(self, audio: bytes, sample_rate: int, channels: int) -> None:
        path = RUNS_DIR / "recordings" / f"{self.state.call_id}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as f:
            f.setnchannels(channels)
            f.setsampwidth(2)
            f.setframerate(sample_rate)
            f.writeframes(audio)
        logger.info(f"Recording saved to {path} (left: caller, right: agent)")

    # --- events --------------------------------------------------------------------------

    def _elapsed(self) -> float:
        return round(time.monotonic() - self._t0, 2)

    def _wire_events(self) -> None:
        user_agg = self.aggregators.user()
        assistant_agg = self.aggregators.assistant()

        @user_agg.event_handler("on_user_turn_started")
        async def on_user_turn_started(aggregator, strategy):
            self._reset_idle()
            if self._goodbye_pending:
                await self._resume_after_goodbye("the caller spoke during the goodbye")

        @user_agg.event_handler("on_user_turn_stopped")
        async def on_user_turn_stopped(aggregator, strategy, message):
            text = (message.content or "").strip() if message else ""
            if not text:
                if self._goodbye_said and not self._closing:
                    await self._close_after_goodbye("noise with no words after the goodbye")
                    return
                await self._resume_if_cut_off()
                return
            self._cut_off = False
            self.state.user_turns += 1
            self.state.last_user_text = text
            if sounds_like_a_date_or_number(text):
                self.state.date_text, self.state.date_turn = text, self.state.user_turns
            self.guardrail.caller_spoke()
            self.turns.append(Turn("borrower", text, at_s=self._elapsed()))
            await self._ui("transcript", {"speaker": "borrower", "text": text})
            self._prune_old_instructions()
            if self.flow_manager.current_node == "greeting" and not self._closing:
                await self._judge_greeting(text)
                return
            if (self._goodbye_said or self._goodbye_pending) and not self._closing:
                # After the goodbye the code, not the model, decides whether the call goes on.
                if self._goodbye_pending:  # (turn-start event not handled yet)
                    await self._resume_after_goodbye("the caller spoke during the goodbye")
                await self._judge_after_goodbye(text)
                return
            await self._check_verify_loop()

        @user_agg.event_handler("on_user_turn_stop_timeout")
        async def on_user_turn_stop_timeout(aggregator):
            # Speech (or noise) cut the agent off but never became words.
            if self._goodbye_said and not self._closing:
                await self._close_after_goodbye("noise with no words after the goodbye")
                return
            await self._resume_if_cut_off()

        @user_agg.event_handler("on_user_turn_idle")
        async def on_user_turn_idle(aggregator):
            await self._on_idle()

        @assistant_agg.event_handler("on_assistant_turn_stopped")
        async def on_assistant_turn_stopped(aggregator, message):
            text = (message.content or "").strip() if message else ""
            if not text:
                return
            self.state.agent_turns += 1
            self._errors["llm"] = 0  # the LLM is answering again
            played_s = self.voice.take_played_s()
            if message.interrupted:
                text = self._keep_only_heard(text, played_s)
            self._last_agent_text = text
            self._goodbye_heard_last = self._goodbye_pending and not message.interrupted
            if self._goodbye_heard_last:
                self._goodbye_played = True
            self.turns.append(Turn("agent", text, lang=self.state.language, at_s=self._elapsed(), interrupted=message.interrupted))
            await self._ui("transcript", {"speaker": "agent", "text": text, "interrupted": message.interrupted})
            if (
                not self._goodbye_pending and not self._goodbye_said and not message.interrupted and not self._closing
                and self.flow_manager.current_node in ("discuss", "callback", "third_party")
                and is_agent_goodbye(text) and caller_intent(self.state.last_user_text) == "close"
                and self.guardrail.functions_running == 0
            ):
                # The model said goodbye in words but didn't call end_call: the code closes, the
                # same way as after the closing node's goodbye (the caller can still speak up).
                logger.info("The agent said goodbye without end_call: closing the call in code")
                self.state.end_reason = self.state.end_reason or "completed"
                self._goodbye_pending = True
                self._goodbye_played = True
                self.voice.hold = True
            if self._goodbye_pending:
                if not message.interrupted and (self._goodbye_task is None or self._goodbye_task.done()):
                    self._goodbye_task = asyncio.create_task(self._end_after_goodbye())
                return
            if message.interrupted and not self._closing:
                self._cut_off = True
                await self._note_interruption(text)
            await self._refresh_node_language()

        @self.latency.event_handler("on_latency_measured")
        async def on_latency(observer, latency_seconds):
            ms = round(latency_seconds * 1000)
            self._pending_latency = ms
            # Attached to the agent turn that this latency precedes.
            await self._ui("latency", {"ms": ms})

        @self.latency.event_handler("on_latency_breakdown")
        async def on_breakdown(observer, breakdown):
            lines = breakdown.turn_contribution_lines()
            logger.info("Latency breakdown:\n" + "\n".join(lines))
            await self._ui("latency_breakdown", {"lines": lines})

        @self.flow_manager.event_handler("on_node_entered")
        async def on_node_entered(flow_manager, entered: NodeEntered):
            self._prune_old_instructions()
            if entered.node == "closing":
                if not self._goodbye_said and is_agent_goodbye(self.guardrail.said_this_response):
                    # The reply that called end_call already said goodbye (golden G05 run
                    # 2026-12-18: "Thank you for your time." then "Take care..."): no second one.
                    self._goodbye_said = True
                    self._goodbye_heard_last = True
                    await self._end_now("end_call right after a reply that said goodbye")
                    return
                if self._goodbye_said and self._goodbye_heard_last:
                    # The caller's last words answered nothing new: no second goodbye.
                    await self._end_now("end_call right after the goodbye")
                    return
                self._goodbye_pending = True
                self._goodbye_played = False
                self._node_before_closing = self._last_node
                # From the goodbye on, every caller turn is held back from the model until the
                # code has judged it (answer it, or end the call).
                self.voice.hold = True
            # In the greeting, a plain "yes" is confirmed in code (see _judge_greeting): hold the
            # caller's turn until it's judged. Released for the rest of the call until the goodbye.
            if entered.node == "greeting":
                self.voice.hold = True
            elif self._last_node == "greeting" and entered.node != "closing":
                self.voice.hold = False
            if entered.node in TERMINAL_NODES:
                self._closing = True
                self._reset_idle()
            self._last_node = entered.node
            await self._ui("node", {"name": entered.node})

        @self.worker.event_handler("on_pipeline_error")
        async def on_pipeline_error(worker, frame):
            await self._on_error(frame)

        @self.worker.event_handler("on_pipeline_finished")
        async def on_pipeline_finished(worker, frame):
            await self.finalize()

        strategy = getattr(self.llm, "strategy", None)
        if strategy is not None:

            @strategy.event_handler("on_service_switched")
            async def on_llm_switched(strategy, service):
                # The failed request produced no reply: ask the new provider.
                await self._ui("provider_switch", {"kind": "llm", "name": service.name})
                await self.worker.queue_frame(LLMRunFrame())

        if self.tts_bundle:

            @self.tts_bundle.switcher.strategy.event_handler("on_service_switched")
            async def on_tts_switched(strategy, service):
                await self._ui("provider_switch", {"kind": "tts", "name": self.tts_bundle.name_of(service)})
                # The persona is fixed for the whole call. If the only voice left would change it,
                # apologise, promise a callback and end, rather than go on as someone else.
                if self.tts_bundle.persona_of(service).gender != self.persona.persona.gender:
                    await self._end_for_voice_failover()

    async def _ui(self, kind: str, data: dict) -> None:
        if kind == "transcript" and data.get("speaker") == "agent" and self._pending_latency is not None:
            data["latency_ms"] = self._pending_latency
            if self.turns:
                self.turns[-1].latency_ms = self._pending_latency
            self._pending_latency = None
        if self.on_ui_event:
            try:
                await self.on_ui_event(kind, data)
            except Exception as e:
                logger.debug(f"UI event {kind} not delivered: {e!r}")

    async def _on_guardrail_block(self, block) -> None:
        await self._ui("guardrail", {"kind": block.kind, "term": block.term})

    def _tts_language_frames(self, lang: Language) -> list:
        frames = []
        if self.tts_bundle:
            active = self.tts_bundle.switcher.strategy.active_service
            # Keep the current voice whenever it can speak the new language: changing the
            # provider would change the speaker mid-call.
            target = active if self.tts_bundle.can_speak(active, lang) else self.tts_bundle.first_for(lang)
            if target is None:
                logger.warning(f"No usable TTS for {lang}; keeping the current voice")
            elif target is not active:
                frames.append(ManuallySwitchServiceFrame(service=target))
            frames.append(
                TTSUpdateSettingsFrame(delta=TTSSettings(language=_pipecat_language(lang, "any")), reach_inactive_services=True)
            )
        return frames

    async def _on_language_change(self, lang: Language) -> None:
        frames = self._tts_language_frames(lang)
        if self.stt and self.stt.name == "deepgram_flux":
            frames.append(STTUpdateSettingsFrame(delta=flux_settings_delta(lang)))
        if frames:
            await self.worker.queue_frames(frames)

    async def _on_reply_language(self, lang: Language) -> list:
        """The model answered in another language without calling switch_language. Switch the
        call to it: the TTS frames returned go out ahead of the sentence, the STT is re-tuned
        now, and the node's language directive is refreshed once the reply has ended."""
        if len(self._caller_langs) >= 2:
            # The caller's own words decide the language (see _follow_caller_language).
            return []
        last = next((t.text for t in reversed(self.turns) if t.speaker == "borrower"), "")
        if lang == "en":
            # An English courtesy ("Thank you for your time.") inside a Hindi call is normal;
            # go back to English only when the caller is speaking English too.
            if written_language(last) != "en":
                return []
        elif caller_message_language(last) not in ("hi", "hinglish"):
            # Hindi from the model alone is the model's slip, not the caller's choice (scripted
            # call 2026-12-18: an English borrower said "Yes. Speaking." and the whole call
            # moved to Hindi). Follow it only if the caller's own last message had Hindi in it.
            return []
        logger.info(f"Agent replied in {lang} without switch_language; switching the call")
        self.state.set_language(lang)
        if self.stt and self.stt.name == "deepgram_flux":
            await self.worker.queue_frame(STTUpdateSettingsFrame(delta=flux_settings_delta(lang)))
        await self._ui("language", {"language": lang})
        self._refresh_node = True
        return self._tts_language_frames(lang)

    def _prune_old_instructions(self) -> None:
        """Keep only the newest step's task message in the LLM context. Flows appends a step's
        instructions on every transition and every language re-render, so a call carried the
        greeting, verify and two or three copies of the discussion instructions at once."""
        tasks = self.flow.task_texts
        msgs = self.context.get_messages()
        idx = [i for i, m in enumerate(msgs) if m.get("role") == "developer" and m.get("content") in tasks]
        if len(idx) <= 1:
            return
        drop = set(idx[:-1])
        self.context.set_messages([m for i, m in enumerate(msgs) if i not in drop])

    async def _follow_caller_language(self, context) -> None:
        """The call speaks the caller's language, decided in code from their last two messages:
        both English -> English, both Hindi -> Hindi, otherwise Hinglish.

        Runs as the caller's turn reaches the LLM, so the reply to that very turn is already in
        the new language (a one-line note goes into the context; the step's full instructions
        are re-rendered after the reply). Voice settings are pushed out after the LLM, so they
        reach the TTS ahead of the reply's text (G14 run: switched one reply too late, and the
        model answered a Hinglish turn in English)."""
        if self._closing:
            return
        msgs = context.get_messages()
        users = [m for m in msgs if m.get("role") == "user" and isinstance(m.get("content"), str)]
        if len(users) <= self._lang_seen_msgs:
            return
        new_msgs, self._lang_seen_msgs = users[self._lang_seen_msgs:], len(users)
        for m in new_msgs:
            heard = caller_message_language(m["content"])
            if heard is not None:
                self._caller_langs.append(heard)
        lang = language_from_last_two(self._caller_langs)
        if lang is None or lang == self.state.language:
            return
        logger.info(f"Caller's last two messages: {self._caller_langs[-2:]}; switching the call {self.state.language} -> {lang}")
        self.state.set_language(lang)
        how = {
            "en": "English",
            "hi": "simple everyday Hindi in Devanagari (keep EMI, payment, link, date in English)",
            "hinglish": "Hinglish: Hindi words in Devanagari (never in Latin letters) with common English words in Latin script",
        }[lang]
        context.add_message({"role": "developer", "content": f"(The caller is now speaking {prompts_language_name(lang)}. "
                                                              f"From this reply on, speak {how}.)"})
        if self.stt and self.stt.name == "deepgram_flux":
            await self.worker.queue_frame(STTUpdateSettingsFrame(delta=flux_settings_delta(lang)))
        for frame in self._tts_language_frames(lang):
            await self.guardrail.push_frame(frame, FrameDirection.DOWNSTREAM)
        await self._ui("language", {"language": lang})
        self._refresh_node = True

    async def _refresh_node_language(self) -> None:
        if not self._refresh_node or self._closing:
            return
        self._refresh_node = False
        node = self.flow.node_by_name(self.flow_manager.current_node)
        if node is not None:
            node["respond_immediately"] = False
            await self.flow_manager.set_node_from_config(node)

    # --- silence -------------------------------------------------------------------------

    def _reset_idle(self) -> None:
        self._idle_checked = False
        if self._idle_task:
            self._idle_task.cancel()
            self._idle_task = None

    async def _on_idle(self) -> None:
        if self._goodbye_said and not self._closing:
            # Silence after a goodbye means the call is over: no "are you still there?".
            await self._close_after_goodbye("silence after the goodbye")
            return
        if self._closing or self._idle_checked:
            return
        self._idle_checked = True
        self._idle_task = asyncio.create_task(self._check_in())

    async def _check_in(self) -> None:
        """Ask whether the caller is still there, unless they're audibly about to speak.

        A second check-in in the same call waits longer, and during verification the line is
        a gentle "take your time" (callers are often finding a date or a number).
        """
        if self._checkins:
            await asyncio.sleep(self.settings.idle_repeat_extra_s)
        while self.voice.caller_recently_heard() or self.voice.bot_speaking:
            await asyncio.sleep(0.5)
            if self._closing:
                return
        if self._closing:
            return
        self._checkins += 1
        node = self.flow_manager.current_node
        # The first check-in is always the gentle one: after a question about money people often
        # just need time (a live call got "hello, are you there?" 7 s after the payment
        # question, 2 s before the caller answered).
        key = "idle_checkin_soft" if self._checkins == 1 else "idle_checkin"
        await self.worker.queue_frame(TTSSpeakFrame(phrase(key, self.state.language)))
        await self._hang_up_if_still_silent()

    async def _note_interruption(self, heard: str) -> None:
        """Tell the model what the caller actually heard before cutting in, so it answers them
        instead of restarting its sentence."""
        note = (
            f'(You were interrupted. The caller heard only: "{heard}". If what they say next is just an '
            "acknowledgement (yes, ok, haan, hmm, ji), carry on from where you stopped without repeating what "
            "they heard. Otherwise respond to what they said; don't restart your earlier sentence, and repeat a "
            "key fact (an amount or date) only if it was cut off.)"
        )
        await self.worker.queue_frame(LLMMessagesAppendFrame(messages=[{"role": "developer", "content": note}], run_llm=False))

    async def _on_unbacked_claim(self) -> None:
        """The model said it had noted/sent/booked something but called no function: the
        sentence wasn't spoken. Ask it to make the call, or ask the caller if it was unclear."""
        if self._closing or self._text_call_retries >= 3:
            return
        self._text_call_retries += 1
        note = ("(You said you had noted, sent or booked something, but you called no function, so nothing "
                "happened and the caller didn't hear it. If the caller clearly asked for it, call the right "
                "function now. If it isn't clear what they meant, ask them one short question.)")
        await self.worker.queue_frame(LLMMessagesAppendFrame(messages=[{"role": "developer", "content": note}], run_llm=True))

    async def _on_text_tool_call(self) -> None:
        """The model wrote a function call as text: it was not spoken and nothing was called, so
        the call would stall (golden G01, 2026-12-17). Remind it and let it try again."""
        if self._text_call_retries >= 2 or self._closing:
            return
        self._text_call_retries += 1
        note = "(Your last reply wrote a function call as text, so nothing was called and the caller heard nothing. Make the call with the function tool, never in the text.)"
        await self.worker.queue_frame(LLMMessagesAppendFrame(messages=[{"role": "developer", "content": note}], run_llm=True))

    async def _resume_if_cut_off(self) -> None:
        """A cough or background noise interrupted the agent and no words followed: carry on
        (the interruption note tells the model where it stopped) instead of going silent."""
        if not self._cut_off or self._closing:
            return
        self._cut_off = False
        logger.info("Interrupted by noise with no words; resuming")
        await self.worker.queue_frame(LLMRunFrame())

    async def _check_verify_loop(self) -> None:
        if self.state.verified or self.flow_manager.current_node != "verify":
            return
        self._verify_turns += 1
        if self._verify_turns == VERIFY_NUDGE_AT:
            note = (
                "(You have asked for verification several times. Don't ask again the same way. If they doubt the "
                "call, reassure them once: they can call Lumen Finance on the number in their loan documents or the "
                "app, or you can call back later (schedule_callback). If they clearly won't verify, call end_call "
                "with reason refused_verification.)"
            )
        elif self._verify_turns == VERIFY_WRAP_UP_AT:
            note = (
                "(Verification isn't happening. Don't ask again. Offer a callback at a better time; if they don't "
                "want one, call end_call with reason refused_verification.)"
            )
        else:
            return
        logger.info(f"Verification loop: caller turn {self._verify_turns} in verify; nudging the model")
        await self.worker.queue_frame(LLMMessagesAppendFrame(messages=[{"role": "developer", "content": note}], run_llm=False))

    async def _hang_up_if_still_silent(self) -> None:
        # Sounds from the caller that never became a turn restart the wait rather than end it.
        while True:
            await asyncio.sleep(self.settings.idle_hangup_s)
            if self._closing:
                return
            if not self.voice.caller_recently_heard(self.settings.idle_hangup_s):
                break
        logger.info("No response after check-in; closing the call")
        self.state.end_reason = "no_response"
        await self._close_scripted("idle_close")

    # --- failures ------------------------------------------------------------------------

    async def _on_error(self, frame) -> None:
        proc = frame.processor
        if proc in self._llm_services:
            kind = "llm"
        elif proc in self._tts_services:
            kind = "tts"
        elif self.stt and proc is self.stt.service:
            kind = "stt"
        else:
            return
        self._errors[kind] += 1
        if kind == "stt":
            # The next call starts on this provider's other key (if there is one).
            bench_key(self.stt.key)
        logger.error(f"{kind.upper()} error with no fallback left ({self._errors[kind]}): {frame.error}")
        if kind == "llm" and not self._closing:
            # A rate limit (HTTP 429) on a free tier usually clears within seconds: retry up to
            # three times with growing waits, saying "one moment" once so it isn't dead air.
            # Any other error gets one retry. The count resets after every successful reply.
            rate_limited = "429" in str(frame.error) or "rate" in str(getattr(frame, "category", "")).lower()
            retries = 3 if rate_limited else 1
            if self._errors[kind] <= retries:
                if self._errors[kind] == 1 and rate_limited:
                    await self.worker.queue_frame(TTSSpeakFrame(phrase("hold", self.state.language), append_to_context=False))
                await asyncio.sleep(1.0 * 2 ** (self._errors[kind] - 1))
                await self.worker.queue_frame(LLMRunFrame())
                return
        limit = {"llm": 1, "tts": 2, "stt": 3}[kind]
        if self._errors[kind] >= limit and not self._closing:
            self.state.end_reason = "technical_failure"
            if kind == "tts":
                # Nothing can be spoken; end the call cleanly.
                self._closing = True
                await self.worker.queue_frame(EndFrame())
            else:
                await self._close_scripted("technical_failure")

    async def _end_after_goodbye(self) -> None:
        """Hang up once the goodbye has finished playing and the caller stayed quiet a moment."""
        while self.voice.bot_speaking:
            await asyncio.sleep(0.05)
        # Text mode (evals) has no audio and nobody can talk over the goodbye.
        grace = GOODBYE_GRACE_S if self.tts_bundle is not None else 0.0
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            if not self._goodbye_pending:
                return
            await asyncio.sleep(0.05)
        if self._goodbye_pending:
            self._goodbye_pending = False
            await self.worker.queue_frame(EndFrame())

    async def _resume_after_goodbye(self, why: str) -> None:
        """The caller has something more to say: go back to where the call was, so the next
        reply answers them (the closing node has no functions and would just say goodbye)."""
        self._goodbye_pending = False
        self._goodbye_said = True
        # Spoken over the goodbye: they haven't heard it, so a goodbye is still owed.
        # Heard only if it finished playing. "Bot not speaking" isn't enough: a live call's
        # "Okay." came while the goodbye was still being generated, and the call ended in silence.
        self._goodbye_heard_last = self._goodbye_played and not self.voice.bot_speaking
        self._end_reason_at_goodbye = self.state.end_reason
        if self._goodbye_task and not self._goodbye_task.done():
            self._goodbye_task.cancel()
        node = self.flow.node_by_name(self._node_before_closing, resumed="goodbye")
        if node is None:
            return
        logger.info(f"Call not ended: {why}; back to {self._node_before_closing}")
        self._closing = False
        self.state.end_reason = None
        node["respond_immediately"] = False
        await self.flow_manager.set_node_from_config(node)

    def _keep_only_heard(self, text: str, played_s: float) -> str:
        """Replace an interrupted reply in the LLM context with the part the caller heard, so the
        model never believes it said what was cut off."""
        if not isinstance(self.tts_bundle, TTSBundle):
            return text  # text mode: everything "spoken" was received
        active = self.tts_bundle.switcher.strategy.active_service
        if self.tts_bundle.name_of(active).split("#")[0] in WORD_TIMESTAMP_TTS:
            return text  # Pipecat already kept only the words that played
        # Sarvam: real audio length per sentence. Others: playback time x speaking rate.
        measured = active.heard_text(text, played_s) if hasattr(active, "heard_text") else None
        heard = measured if measured is not None else heard_part(text, played_s)
        if heard.strip() == text.strip():
            return text
        replace_assistant_message(self.context, text, heard or "…")
        how = "sentence audio" if measured is not None else "speaking rate"
        logger.info(f"Interrupted after {played_s:.1f}s ({how}): context keeps {len(heard.split())} of {len(text.split())} words")
        return heard

    async def _judge_greeting(self, text: str) -> None:
        """A plain "yes / haan / speaking" to "Am I speaking with ...?" confirms the borrower in
        code, one LLM round sooner; anything else goes to the model as usual."""
        b = self.state.borrower
        if not is_plain_yes(text, [b.full_name, b.first_name, b.full_name_hi]):
            await self.voice.release()
            return
        logger.info(f"Greeting: {text!r} confirms the borrower (no LLM round)")
        self.voice.drop_held(ending=False)
        node = self.flow.greeting_node(first=False)
        schema = next(f for f in node["functions"] if f.name == "confirm_identity")
        _, next_node = await schema.handler({"who": "borrower"}, self.flow_manager)
        if next_node:
            await self.flow_manager.set_node_from_config(next_node)

    async def _judge_after_goodbye(self, text: str) -> None:
        # A payment day the call hasn't recorded is new business, not a "bye" (G12 run
        # 2026-12-18: "परसों कर दूंगा" after the goodbye was closed on, and the promise lost).
        if self.state.payment_plan is None and not self.state.already_paid and relative_day_offset(text):
            logger.info(f"After the goodbye, caller gave a payment day {text!r}: continue")
            self._goodbye_heard_last = False
            await self.voice.release()
            return
        verdict = await after_goodbye_intent(self.settings, self._last_agent_text, text)
        logger.info(f"After the goodbye, caller said {text!r}: {verdict}")
        if verdict == "close":
            await self._close_after_goodbye(f"caller closed after the goodbye: {text!r}")
        else:
            self._goodbye_heard_last = False
            await self.voice.release()

    async def _close_after_goodbye(self, why: str) -> None:
        """End the call; say a short goodbye first unless the last thing heard was the goodbye."""
        self.voice.drop_held()
        if self._goodbye_heard_last:
            await self._end_now(why)
        else:
            await self._close_with_short_goodbye(why)

    async def _close_with_short_goodbye(self, why: str) -> None:
        logger.info(f"Ending call: {why}")
        self._goodbye_pending = False
        self._closing = True
        self.guardrail.muted = True  # the LLM may still be answering "okay": don't speak it
        if self.state.end_reason is None:
            self.state.end_reason = self._end_reason_at_goodbye or "completed"
        await self.flow_manager.set_node_from_config(self.flow.scripted_end_node("closing_short", "goodbye_short"))

    async def _end_now(self, why: str) -> None:
        """Hang up at once, saying nothing more (the goodbye has already been spoken)."""
        logger.info(f"Ending call: {why}")
        self._goodbye_pending = False
        self._closing = True
        if self.state.end_reason is None:
            self.state.end_reason = self._end_reason_at_goodbye or "completed"
        await self.worker.cancel(reason=why)

    async def _end_for_voice_failover(self) -> None:
        logger.error("TTS failover to a voice that doesn't match the persona: ending the call")
        await self._end_with_technical_apology("Voice service failed over to a different voice; told the caller we'd call back shortly.")

    async def _end_with_technical_apology(self, note: str) -> None:
        """"I'm sorry, I'm facing a technical issue. I'll call you back shortly." and end."""
        if self._closing:
            return
        self.state.end_reason = "technical_failure"
        self.state.note(note)
        self.guardrail.muted = True  # a fixed line, said as written; a late LLM reply is not spoken
        self._closing = True
        # Cancel a model request that may still be running, so the line isn't queued behind it.
        await self.voice.broadcast_interruption()
        await self.flow_manager.set_node_from_config(self.flow.scripted_end_node("technical_failure", "voice_failover"))

    def _start_thinking_timer(self) -> None:
        self._cancel_thinking_timer()
        self._thinking_task = asyncio.create_task(self._thinking_filler())

    def _on_bot_started(self) -> None:
        if self._own_line_starting:  # our own holding line, not the reply
            self._own_line_starting = False
            return
        self._cancel_thinking_timer()

    def _cancel_thinking_timer(self) -> None:
        if self._thinking_task is not None:
            self._thinking_task.cancel()
            self._thinking_task = None

    async def _thinking_filler(self) -> None:
        """Dead air while the model is slow (or the only provider left is): a holding line at
        THINKING_FILLER_S, a second at THINKING_SECOND_S, and at THINKING_GIVE_UP_S an apology
        with a callback promise instead of more silence. Lines are pushed after the LLM so they
        aren't queued behind the very reply they cover, and kept out of the LLM context."""
        cfg = self.settings
        start = time.monotonic()
        replies = self.guardrail.emit_count

        def replied() -> bool:
            return self.guardrail.emit_count != replies
        for at, key in ((cfg.thinking_filler_s, "thinking"), (cfg.thinking_second_s, "thinking_slow")):
            try:
                await asyncio.sleep(max(0.0, at - (time.monotonic() - start)))
            except asyncio.CancelledError:
                return
            if self._closing or self.voice.caller_speaking or replied():
                return
            if self.voice.bot_speaking:  # still saying the previous holding line
                continue
            logger.info(f"Reply slow to start: covering the silence ({key})")
            self._own_line_starting = True
            await self.guardrail.push_frame(
                TTSSpeakFrame(phrase(key, self.state.language), append_to_context=False), FrameDirection.DOWNSTREAM
            )
        try:
            await asyncio.sleep(max(0.0, cfg.thinking_give_up_s - (time.monotonic() - start)))
        except asyncio.CancelledError:
            return
        if self._closing or self.voice.caller_speaking or replied():
            return
        logger.error(f"No reply after {cfg.thinking_give_up_s:.0f}s: apologising and ending the call")
        await self._end_with_technical_apology("No reply from the language model; told the caller we'd call back shortly.")
    async def _close_scripted(self, key: str) -> None:
        self._closing = True
        await self.flow_manager.set_node_from_config(self.flow.scripted_end_node(key, key))
