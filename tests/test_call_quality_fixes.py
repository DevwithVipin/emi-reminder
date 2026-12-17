"""Fixes from the live call of 2026-12-18 (golden G13): persona slip before "।", Hinglish not
followed, goodbye without end_call, two questions per reply, an action claimed with no tool
call, and old step instructions piling up in the context."""

import json

import pytest

from lumen_agent.language import caller_message_language, everyday_words, language_from_last_two
from lumen_agent.persona import agree_grammar, set_gender
from lumen_agent.pipeline import is_agent_goodbye
from lumen_agent.textmode import last_user_text
from test_session_e2e import happy_path_policy, run_call


@pytest.mark.parametrize("text,want", [
    ("समझ गया। तो बताइए", "समझ गई। तो बताइए"),
    ("समझ गया?", "समझ गई?"),
    ("मैं भेज देता हूँ।", "मैं भेज देती हूँ।"),
    ("मैं कर रहा हूँ।", "मैं कर रही हूँ।"),
])
def test_female_forms_before_any_punctuation(text, want):
    set_gender("female")
    try:
        assert agree_grammar(text) == want
    finally:
        set_gender(None)


@pytest.mark.parametrize("text,want", [
    ("क्या late charges क्या हैं अगर मैं time से नहीं कर पाता?", "hinglish"),
    ("Like, I'm not available tomorrow. You can call me some other day.", "en"),
    ("आप कभी भी कर सकते हैं दिन में.", "hi"),
    ("salary aane ke baad kar dunga", "hi"),  # Hindi in Latin letters
    ("हां हां.", None),
    ("तीस january nineteen seventy nine.", None),  # a DOB in English words says nothing
])
def test_caller_message_language(text, want):
    assert caller_message_language(text) == want


@pytest.mark.parametrize("recent,want", [
    (["en"], None),
    (["hi", "en", "en"], "en"),
    (["en", "hi", "hi"], "hi"),
    (["hi", "en"], "hinglish"),
    (["hinglish", "hi"], "hinglish"),
])
def test_language_from_last_two(recent, want):
    assert language_from_last_two(recent) == want


def test_everyday_words_replace_formal_hindi():
    out = everyday_words("कौन‑सा समय आपके लिए सुविधाजनक रहेगा? मैं अभी सटीक राशि नहीं बता सकती। भुगतान लिंक भेज दूँ?")
    assert out == "कौन‑सा समय आपके लिए ठीक रहेगा? मैं अभी exact amount नहीं बता सकती। payment link भेज दूँ?"


@pytest.mark.parametrize("text,want", [
    ("बहुत बढ़िया, मोहम्मद जी। हमारी टीम बाईस दिसंबर को दोपहर दो बजे आपको कॉल करेगी। धन्यवाद।", True),
    ("Thanks, Rahul. Have a good day!", True),
    ("धन्यवाद, आपकी identity verify हो गई। आप कब तक payment कर पाएँगे?", False),
    ("Thank you for telling me. I will note it down.", False),
])
def test_agent_goodbye(text, want):
    assert is_agent_goodbye(text) == want


def goodbye_without_end_call_policy(messages, tools):
    """Like the live call: the model says goodbye in words and never calls end_call."""
    last = messages[-1]
    if "record_payment_plan" in tools and last.get("role") == "user" and "that's all" in last_user_text(messages).lower():
        return [("say", "Great, Rahul. We'll see the payment on the twentieth. Thank you!")]
    return happy_path_policy(messages, tools)


async def test_goodbye_without_end_call_closes_the_call(tmp_path):
    session, speech, store = await run_call(
        goodbye_without_end_call_policy,
        ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on the 20th.", "No, that's all."],
        tmp_path,
    )
    texts = [s.text for s in speech.spoken]
    assert texts[-1] == "Great, Rahul. We'll see the payment on the twentieth. Thank you!"
    assert not any("still there" in t.lower() for t in texts)
    assert session.record.end_reason == "completed"
    assert session.record.outcome == "promise_to_pay"


def two_questions_and_claim_policy(messages, tools):
    last = messages[-1]
    role = last.get("role")
    user = last_user_text(messages).lower()
    if "record_payment_plan" in tools:
        if role == "developer" and "called no function" in str(last.get("content")):
            return [("say", "Just to be sure, is the twenty-second for the call or for the payment?")]
        if role == "user" and "22" in user:
            # Claims an action it never took (live call: "योजना नोट कर ली है").
            return [("say", "I've noted your payment for the twenty-second. Shall I send the link?")]
        if role == "user" and "money" in user:
            return [("say", "I understand. When would suit you for a call from our team? And which date could you pay?")]
    return happy_path_policy(messages, tools)


async def test_one_question_per_reply_and_no_unbacked_claims(tmp_path):
    session, speech, store = await run_call(
        two_questions_and_claim_policy,
        ["Yes, speaking.", "It's fourteenth March 1988.", "I don't have the money right now.", "OK do it on the 22nd.", "Bye."],
        tmp_path,
    )
    texts = [s.text for s in speech.spoken]
    asked = next(t for t in texts if "When would suit you" in t)
    assert "which date" not in asked  # the second question was dropped
    assert not any("I've noted" in t for t in texts)  # no tool call behind it: not spoken
    assert any("is the twenty-second for the call or for the payment" in t for t in texts)  # asked instead
    assert session.state.payment_plan is None


async def test_only_the_current_steps_instructions_stay_in_context(tmp_path):
    session, speech, store = await run_call(
        happy_path_policy,
        ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on the 20th.", "No, that's all. Bye."],
        tmp_path,
    )
    tasks = [m for m in session.context.get_messages()
             if m.get("role") == "developer" and m.get("content") in session.flow.task_texts]
    assert len(tasks) <= 2  # the discussion step's, plus the closing step's added after the last turn
    assert not any("verify identity" in m["content"] for m in tasks)


@pytest.mark.parametrize("text", [
    "भेज दिया है Arjun जी, SMS और WhatsApp दोनों पर आ जाएगा। Thank you for your time.",
    "उम्मीद है जल्द सब ठीक हो जाएगा, अपना ध्यान रखिए।",
])
def test_more_goodbyes_are_recognised(text):
    assert is_agent_goodbye(text)


def test_cjk_slip_is_removed():
    from lumen_agent.guardrails.processor import _FOREIGN_SCRIPT

    assert _FOREIGN_SCRIPT.sub("", "क्या मैं team को आपका call back安排 कर दूँ?") == "क्या मैं team को आपका call back कर दूँ?"


@pytest.mark.parametrize("text,want", [
    ("टीम की टीम आपको आज ही जल्द ही कॉल करेगी।", "टीम आपको आज ही जल्द ही कॉल करेगी।"),  # live call 2026-12-18
    ("I will send the the link now.", "I will send the link now."),
    ("आपको आपको link भेज दिया है।", "आपको link भेज दिया है।"),
    ("payment link, payment link भेज दूँ?", "payment link भेज दूँ?"),
    ("team ki team call karegi", "team call karegi"),
    ("धीरे धीरे कर दीजिए।", "धीरे धीरे कर दीजिए।"),
    ("बात की बात में हो गया।", "बात की बात में हो गया।"),
    ("क्या क्या लगेगा?", "क्या क्या लगेगा?"),
    ("the fourteenth of March, nineteen nineteen.", "the fourteenth of March, nineteen nineteen."),
])
def test_repeated_words_are_removed(text, want):
    from lumen_agent.speech.repeats import remove_repeats

    assert remove_repeats(text) == want


@pytest.mark.parametrize("text,want", [
    ("बढ़िया Irfan जी, तो बाकी कुछ नहीं। धन्यवाद, आपका दिन अच्छा रहे।", True),  # golden G13 run 2026-12-18
    ("Team जल्द ही आपसे contact करेगी।", False),
])
def test_goodbye_anywhere_in_the_last_sentence(text, want):
    assert is_agent_goodbye(text) == want


def test_echoed_closing_instruction_is_not_spoken():
    from lumen_agent.guardrails.processor import is_meta_talk

    assert is_meta_talk("The situation: the caller couldn't be verified, shared money trouble, and I'm ending the call.")
