from datetime import date

import pytest
from pipecat.frames.frames import (
    FunctionCallResultFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from lumen_agent.data import BorrowerRepository
from lumen_agent.flow.state import CallState
from lumen_agent.guardrails.filter import SAFE_LINES
from lumen_agent.guardrails.processor import GuardrailProcessor, split_complete

TODAY = date(2027, 1, 10)


def chunks(text: str, size: int = 7) -> list[LLMTextFrame]:
    return [LLMTextFrame(text[i : i + size]) for i in range(0, len(text), size)]


async def run(state: CallState, text: str) -> str:
    blocks = []

    async def on_block(b):
        blocks.append(b)

    proc = GuardrailProcessor(state, TODAY, on_block=on_block)
    frames = [LLMFullResponseStartFrame(), *chunks(text), LLMFullResponseEndFrame()]
    down, _ = await run_test(proc, frames_to_send=frames)
    return "".join(f.text for f in down if isinstance(f, LLMTextFrame))


def make_state(verified: bool) -> CallState:
    s = CallState(borrower=BorrowerRepository().get("B001"))
    s.verified = verified
    return s


def test_split_complete():
    assert split_complete("Hi there. How are") == (["Hi there. "], "How are")
    assert split_complete("Pay Rs. 500 today. Ok") == (["Pay Rs. 500 today. "], "Ok")
    assert split_complete("At 6 p.m. tomorrow. Ok") == (["At 6 p.m. tomorrow. "], "Ok")
    assert split_complete("नमस्ते। आप") == (["नमस्ते। "], "आप")
    assert split_complete("Really?! Yes") == (["Really?! "], "Yes")


async def test_passes_clean_text_and_spells_numbers():
    s = make_state(True)
    out = await run(s, "Your EMI of ₹12,500 is due on the fifth. Shall I send a link?")
    assert out == "Your EMI of twelve thousand five hundred rupees is due on the fifth. Shall I send a link? "
    assert s.guardrail_blocks == 0


async def test_blocks_disclosure_before_verification():
    s = make_state(False)
    out = await run(s, "Hi Rahul. Your EMI of 12500 is due. It is pending too.")
    # One safe line, not two, even though two sentences were blocked.
    assert out == "Hi Rahul. " + SAFE_LINES["disclosure"]["en"] + " "
    assert s.guardrail_blocks == 2


async def test_drops_threat_and_falls_back_when_nothing_left():
    s = make_state(True)
    out = await run(s, "We will take legal action.")
    assert out == SAFE_LINES["empty"]["en"]
    assert s.guardrail_blocks == 1


async def test_strips_think_blocks():
    s = make_state(True)
    out = await run(s, "<think>The user owes money, maybe threaten police.</think>Sure, I can help.")
    assert out == "Sure, I can help. "
    assert s.guardrail_blocks == 0


async def test_interruption_discards_buffer():
    s = make_state(True)
    proc = GuardrailProcessor(s, TODAY)
    frames = [
        LLMFullResponseStartFrame(),
        LLMTextFrame("Your EMI is twelve thou"),
        SleepFrame(sleep=0.1),  # system frames jump the queue; let the text arrive first
        InterruptionFrame(),
        LLMFullResponseEndFrame(),
    ]
    down, _ = await run_test(proc, frames_to_send=frames)
    assert not [f for f in down if isinstance(f, LLMTextFrame)]


class _VerifyOnPass(GuardrailProcessor):
    """Flips state.verified as a marker frame passes: the verify tool finishing while the
    response's text is still buffered, which is what happens in a live pipeline."""

    async def process_frame(self, frame, direction):
        if isinstance(frame, LLMTextFrame) and frame.text == "<verify>":
            self._state.verified = True
            return
        await super().process_frame(frame, direction)


async def test_text_from_the_response_that_calls_verify_counts_as_unverified():
    s = make_state(False)
    proc = _VerifyOnPass(s, TODAY)
    frames = [
        LLMFullResponseStartFrame(),
        LLMTextFrame("Thanks. Your EMI of 12500 is"),  # "is" is still buffered…
        LLMTextFrame("<verify>"),  # …when the verify tool succeeds
        FunctionCallResultFrame(function_name="verify_identity", tool_call_id="c1", arguments={},
                                result={"status": "verified"}),
        LLMTextFrame(" due."),
        LLMFullResponseEndFrame(),
        # The next response (after the tool result) may disclose.
        LLMFullResponseStartFrame(),
        LLMTextFrame("Your EMI of ₹12500 is due."),
        LLMFullResponseEndFrame(),
    ]
    down, _ = await run_test(proc, frames_to_send=frames)
    out = "".join(f.text for f in down if isinstance(f, LLMTextFrame))
    assert out == ("Thanks. " + SAFE_LINES["disclosure"]["en"] + " "
                   + "Your EMI of twelve thousand five hundred rupees is due. ")
    assert s.guardrail_blocks == 1


async def test_reply_in_hindi_switches_the_call_before_the_sentence_is_spoken():
    from pipecat.frames.frames import TTSUpdateSettingsFrame

    s = make_state(True)
    s.set_language("en")
    seen = []

    async def on_lang(lang):
        seen.append(lang)
        s.set_language(lang)
        return [TTSUpdateSettingsFrame(delta=None)]

    proc = GuardrailProcessor(s, TODAY, on_reply_language=on_lang)
    text = "OK. जी हाँ, यह आपकी home loan की EMI है। क्या आप कल तक payment कर पाएंगे?"
    down, _ = await run_test(proc, frames_to_send=[LLMFullResponseStartFrame(), *chunks(text), LLMFullResponseEndFrame()])
    kinds = [type(f).__name__ for f in down if isinstance(f, (LLMTextFrame, TTSUpdateSettingsFrame))]
    assert seen == ["hi"]  # once, not per sentence; "OK." is too short to judge
    assert kinds[:3] == ["LLMTextFrame", "TTSUpdateSettingsFrame", "LLMTextFrame"]
    assert s.language == "hi" and s.languages_used == ["en", "hi"]


async def test_garbled_set_phrase_is_repaired():
    s = make_state(True)
    s.set_language("hi")
    out = await run(s, "कोई बात Arjun, मैं समझ सकती हूँ।")
    assert out.startswith("कोई बात नहीं, Arjun")
