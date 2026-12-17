"""An interrupted reply stays in the LLM context only as far as the caller heard it.

Live call 2026-12-17 (c_fb7a331e64e4): Sarvam gives no word timestamps, so a reply cut off
after two seconds stayed in the context in full and the model believed the caller had heard
"Shall I send the payment link to your phone now?"."""

from pipecat.processors.aggregators.llm_context import LLMContext

from lumen_agent.pipeline import heard_part, replace_assistant_message

REPLY = "Understood. So you'll pay before the due date on Tuesday, the twenty-second. Shall I send the payment link to your phone now?"


def test_only_the_words_played_are_kept():
    heard = heard_part(REPLY, 2.0)  # about five words at 2.7 words a second
    assert heard == "Understood. So you'll pay before…"
    assert "payment link" not in heard


def test_nothing_played_keeps_nothing_and_nearly_all_keeps_all():
    assert heard_part(REPLY, 0.0) == ""
    assert heard_part(REPLY, 30.0) == REPLY


def test_hindi_uses_its_own_rate():
    hi = "ठीक है राहुल जी, मैं आपको अभी payment link भेज देती हूँ ताकि आप आसानी से भुगतान कर सकें।"
    heard = heard_part(hi, 1.0)
    assert heard == "ठीक है…"


def test_context_message_is_replaced_with_the_heard_part():
    ctx = LLMContext(messages=[
        {"role": "user", "content": "will try to pay"},
        {"role": "assistant", "content": REPLY},
    ])
    heard = heard_part(REPLY, 2.0)
    assert replace_assistant_message(ctx, REPLY, heard)
    assert ctx.get_messages()[-1]["content"] == heard
    assert ctx.get_messages()[0]["content"] == "will try to pay"
    assert not replace_assistant_message(ctx, "something never said", "x")
