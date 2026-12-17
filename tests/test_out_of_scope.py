import pytest

from lumen_agent.flow.phrases import phrase
from lumen_agent.guardrails.filter import SAFE_LINES
from lumen_agent.guardrails.processor import is_fake_action


@pytest.mark.parametrize("text", [
    "मैं अभी हमारे सिस्टम में जाँच कर लेती हूँ।",          # live call 2026-12-17 (Irfan)
    "मैं पता करके बताती हूँ।",
    "Let me check the exact late fee for you.",
    "I'll find out and get back to you.",
    "Main check karke batati hoon.",
])
def test_made_up_actions_are_caught(text):
    assert is_fake_action(text)


@pytest.mark.parametrize("text", [
    "आप SMS में link check कर लीजिए।",
    "Please check the SMS on your phone.",
    "I've sent the payment link to your phone.",
    "Loan agreement के अनुसार late payment charge लग सकता है।",
])
def test_ordinary_lines_pass(text):
    assert not is_fake_action(text)


def test_callback_offer_and_fillers_are_in_every_language_and_feminine():
    for lang in ("en", "hi", "hinglish"):
        assert SAFE_LINES["no_info"][lang]
        assert phrase("filler_check", lang) and phrase("thinking", lang)
    assert "करवा सकती हूँ" in SAFE_LINES["no_info"]["hi"]


@pytest.mark.parametrize("text", [
    "बस एक छोटा सा security check कर लेती हूँ, आपकी date of birth बताइए।",
    "Let me just verify your identity first.",
])
def test_the_identity_check_is_not_a_made_up_action(text):
    assert not is_fake_action(text)


def test_echoed_end_instruction_is_self_talk():
    from lumen_agent.guardrails.processor import is_meta_talk

    assert is_meta_talk("The call has ended.")
    assert is_meta_talk("कॉल समाप्त हो गई।")
    assert not is_meta_talk("Thank you, the call will be from our team.")
