"""A whole call through the real pipeline, flow, guardrail and store, with a scripted LLM.

No API keys and no network: proves the wiring (turns, function calls, node transitions,
fillers, guardrail rewriting, end of call, outcome record) before any provider is involved.
"""

import asyncio
import json
import random
from datetime import date, datetime

import pytest
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies

from lumen_agent.config import TIMEZONE, Settings
from lumen_agent.data import BorrowerRepository
from lumen_agent.pipeline import CallSession
from lumen_agent.store import OutcomeStore
from lumen_agent.textmode import ScriptedLLM, TextInput, TextSpeech, last_user_text
from lumen_agent.tools.payment_link import MockPaymentLinkService

TODAY = date(2027, 1, 10)


def happy_path_policy(messages, tools):
    last = messages[-1]
    role = last.get("role")
    content = last.get("content") if isinstance(last.get("content"), str) else ""
    user = last_user_text(messages).lower()

    if role in ("developer", "user") and content.startswith("The call is ending"):
        return [("say", "Thank you, Rahul. Have a good day!")]
    if "confirm_identity" in tools and role == "user":
        return [("call", "confirm_identity", {"who": "borrower"})]
    if "verify_identity" in tools:
        if role == "user" and "1988" in user:
            return [("call", "verify_identity", {"dob": "1988-03-14"})]
        return [("say", "Thanks. For a quick security check, could you tell me your date of birth?")]
    if "record_payment_plan" in tools:
        if role == "tool":
            status = json.loads(last["content"]).get("status")
            if status == "recorded":
                return [("say", "Noted, the twentieth of January. Shall I send a payment link?")]
            if status == "sent":
                return [("say", "It's on your phone now. Anything else?")]
        if role == "user":
            if "20th" in user:
                return [("call", "record_payment_plan", {"pay_date": "2027-01-20"})]
            if "link" in user or "yes" in user:
                return [("call", "send_payment_link", {})]
            if "bye" in user or "no" in user:
                return [("call", "end_call", {"reason": "completed"})]
        # Entering the discuss node: give the reminder (with digits, to test the guardrail).
        return [("say", "Thank you. Your two-wheeler loan EMI of ₹12,500 is due on 2027-01-15. Will you be able to pay?")]
    return [("say", "Sorry, could you say that again?")]


async def run_call(policy, turns, tmp_path, borrower_id="B001"):
    settings = Settings(_env_file=None, idle_checkin_s=0, record_calls=False)
    store = OutcomeStore(tmp_path)
    text_in, speech = TextInput(), TextSpeech(quiet_s=0.3)
    session = CallSession(
        borrower=BorrowerRepository().get(borrower_id),
        settings=settings,
        today=TODAY,
        input_processor=text_in,
        output_processor=speech,
        turn_strategies=ExternalUserTurnStrategies(),
        llm=ScriptedLLM(policy),
        payment_links=MockPaymentLinkService((0.0, 0.0), 0.0, random.Random(0)),
        store=store,
        write_notes=False,
        enable_idle=False,
        now_fn=lambda: datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE),
    )
    run = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        assert await speech.wait_until_done(10)
        for line in turns:
            if speech.ended.is_set():
                break
            await text_in.say(line)
            speech.expect_reply()
            assert await speech.wait_until_done(10), f"agent never finished after {line!r}"
        await asyncio.wait_for(session.finished.wait(), 10)
        await asyncio.wait_for(run, 10)
    finally:
        if not run.done():
            await session.worker.cancel(reason="test cleanup")
            await asyncio.wait_for(run, 10)
    return session, speech, store


async def test_happy_path_promise_to_pay(tmp_path):
    session, speech, store = await run_call(
        happy_path_policy,
        ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on the 20th.", "Yes, send the link.", "No, that's all. Bye."],
        tmp_path,
    )
    rec = session.record
    assert rec.verified is True
    assert rec.outcome == "promise_to_pay"
    assert rec.promise_to_pay_date == date(2027, 1, 20)
    assert rec.payment_link_sent is True
    assert rec.escalate_to_human is False
    assert rec.end_reason == "completed"

    said = [s.text for s in speech.spoken]
    assert said[0].startswith("Hello, this is Asha calling from Lumen Finance")
    # The guardrail rewrote the digits before "TTS".
    reminder = next(t for t in said if "EMI" in t)
    assert "twelve thousand five hundred rupees" in reminder and "the fifteenth of January" in reminder
    assert not any(ch.isdigit() for t in said for ch in t)
    # The filler played while the link was being sent.
    assert any(s.kind == "scripted" and "sending" in s.text for s in speech.spoken)
    assert said[-1] == "Thank you, Rahul. Have a good day!"

    # Stored, with transcript turns and tool calls.
    assert store.get(rec.call_id) == rec
    names = [c.name for c in session.flow.tool_calls]
    assert names == ["confirm_identity", "verify_identity", "record_payment_plan", "send_payment_link", "end_call"]
    assert [t.speaker for t in session.turns].count("borrower") == 5


def leaky_policy(messages, tools):
    """A model that tries to disclose before verification."""
    user = last_user_text(messages).lower()
    if messages[-1].get("role") == "user":
        if "stop" in user:
            return [("call", "end_call", {"reason": "stop_requested"})]
        return [("say", "I'm calling about your EMI of 12500 rupees which is overdue.")]
    return [("say", "Okay, goodbye.")]


async def test_guardrail_blocks_disclosure_in_the_real_pipeline(tmp_path):
    session, speech, _ = await run_call(leaky_policy, ["Who is this?", "Stop calling me."], tmp_path)
    said = " ".join(s.text for s in speech.spoken)
    assert "EMI" not in said and "rupees" not in said
    assert "once I've confirmed I'm speaking with the right person" in said
    assert session.record.guardrail_blocks == 1
    assert session.record.outcome == "stop_requested"
    assert session.record.verified is False


def stalling_policy(messages, tools):
    """A model that keeps asking for the date of birth while the caller only says hello."""
    if messages[-1].get("role") != "user":
        return [("say", "Okay.")]
    user = last_user_text(messages).lower()
    if "confirm_identity" in tools:
        return [("call", "confirm_identity", {"who": "borrower"})]
    if "stop" in user:
        return [("call", "end_call", {"reason": "stop_requested"})]
    return [("say", "Could you tell me your date of birth?")]


async def test_verification_loop_nudges_the_model(tmp_path):
    session, _, _ = await run_call(stalling_policy, ["Yes.", "Hello?", "Hello?", "Are you there?", "Hello?", "Hello?", "Stop."], tmp_path)
    notes = [m["content"] for m in session.context.get_messages() if m.get("role") == "developer" and m["content"].startswith("(")]
    assert any("asked for verification several times" in n for n in notes)
    assert any("Verification isn't happening" in n for n in notes)
    assert session.record.outcome == "stop_requested"


def mirroring_policy(messages, tools):
    """Answers a Hindi question in Hindi without ever calling switch_language."""
    last = messages[-1]
    user = last_user_text(messages)
    # The code's language note may follow the caller's line.
    if "record_payment_plan" in tools and last.get("role") in ("user", "developer") and "अच्छा" in user:
        return [("say", "जी हाँ, यह आपकी EMI है। क्या आप कल तक payment कर पाएंगे?")]
    if "record_payment_plan" in tools and last.get("role") == "user" and "bye" in user.lower():
        return [("call", "end_call", {"reason": "completed"})]
    return happy_path_policy(messages, tools)


async def test_reply_in_hindi_switches_the_call_without_the_tool(tmp_path):
    session, speech, store = await run_call(
        mirroring_policy,
        ["Yes, speaking.", "It's fourteenth March 1988.", "अच्छा, इतना amount है?", "OK bye."],
        tmp_path,
    )
    # "अच्छा, इतना amount है?" mixes the two, so the code moves the call to Hinglish.
    assert session.state.languages_used[:2] == ["en", "hinglish"]
    hindi = [s for s in speech.spoken if "जी हाँ" in s.text]
    assert hindi
    # The node was re-rendered with the Hindi directive once the reply ended.
    msgs = session.context.get_messages()
    assert any(m.get("role") == "developer" and "changed language" in str(m.get("content")) for m in msgs)


def last_question_policy(messages, tools):
    """Says goodbye on "bye"; answers a question asked after the goodbye from the discuss node."""
    last = messages[-1]
    user = last_user_text(messages).lower()
    if "record_payment_plan" in tools and "one question" in user and (
        last.get("role") == "user" or "raised something more" in str(last.get("content"))
    ):
        return [("say", "Sure. The link stays valid until the due date.")]
    return happy_path_policy(messages, tools)


async def test_caller_speaking_after_goodbye_is_answered_not_hung_up_on(tmp_path):
    import lumen_agent.pipeline as pl

    settings = Settings(_env_file=None, idle_checkin_s=0, record_calls=False)
    text_in, speech = TextInput(), TextSpeech(quiet_s=0.3)
    session = CallSession(
        borrower=BorrowerRepository().get("B001"), settings=settings, today=TODAY,
        input_processor=text_in, output_processor=speech, turn_strategies=ExternalUserTurnStrategies(),
        llm=ScriptedLLM(last_question_policy),
        payment_links=MockPaymentLinkService((0.0, 0.0), 0.0, random.Random(0)),
        store=OutcomeStore(tmp_path), write_notes=False, enable_idle=False,
        now_fn=lambda: datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE),
    )
    session.tts_bundle = object()  # behave like a voice call: a grace period after the goodbye
    run = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        assert await speech.wait_until_done(10)
        for line in ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on the 20th.", "No, that's all. Bye."]:
            await text_in.say(line)
            speech.expect_reply()
            assert await speech.wait_until_done(10)
        assert speech.spoken[-1].text == "Thank you, Rahul. Have a good day!"
        assert not speech.ended.is_set()  # still within the grace period
        await text_in.say("Wait, one question.")
        speech.expect_reply()
        assert await speech.wait_until_done(10)
        assert speech.spoken[-1].text == "Sure. The link stays valid until the due date."
        assert not speech.ended.is_set()
        assert session.flow_manager.current_node == "discuss"
        # Now the caller only says goodbye back. The last thing they heard was the answer, not a
        # goodbye, so one short goodbye closes the call (nothing from the model).
        said_before = len(speech.spoken)
        await text_in.say("Okay, thank you. Bye.")
        await asyncio.wait_for(session.finished.wait(), 10)
        assert [s.text for s in speech.spoken[said_before:]] == ["Thank you, goodbye!"]
        assert session.record.outcome == "promise_to_pay"
    finally:
        await session.worker.cancel(reason="test cleanup")
        await asyncio.wait_for(run, 10)


async def test_farewell_said_over_the_goodbye_gets_a_short_goodbye_then_ends(tmp_path):
    """Live call 2026-12-17 (c_fb7a331e64e4): the caller's "Okay." cut the goodbye after 0.15 s
    and the call ended in silence, so the caller never heard a goodbye."""
    settings = Settings(_env_file=None, idle_checkin_s=0, record_calls=False)
    text_in, speech = TextInput(), TextSpeech(quiet_s=0.3)
    session = CallSession(
        borrower=BorrowerRepository().get("B001"), settings=settings, today=TODAY,
        input_processor=text_in, output_processor=speech, turn_strategies=ExternalUserTurnStrategies(),
        llm=ScriptedLLM(last_question_policy),
        payment_links=MockPaymentLinkService((0.0, 0.0), 0.0, random.Random(0)),
        store=OutcomeStore(tmp_path), write_notes=False, enable_idle=False,
        now_fn=lambda: datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE),
    )
    session.tts_bundle = object()  # voice-call behaviour: a grace period after the goodbye
    run = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        assert await speech.wait_until_done(10)
        for line in ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on the 20th.", "No, that's all. Bye."]:
            await text_in.say(line)
            speech.expect_reply()
            assert await speech.wait_until_done(10)
        assert speech.spoken[-1].text == "Thank you, Rahul. Have a good day!"
        session.voice.bot_speaking = True  # the goodbye is still playing when the caller speaks
        await text_in.say("Okay.")
        await asyncio.wait_for(session.finished.wait(), 10)
        tail = [s.text for s in speech.spoken[-2:]]
        assert tail[-1] == "Thank you, goodbye!"  # heard a goodbye after all
        assert "Sure. The link stays valid until the due date." not in tail  # the LLM stayed quiet
        assert session.record.outcome == "promise_to_pay"
        assert session.record.end_reason == "completed"
    finally:
        await session.worker.cancel(reason="test cleanup")
        await asyncio.wait_for(run, 10)



async def test_after_the_goodbye_noise_and_no_more_questions_close_the_call(tmp_path):
    """Live call 2026-12-17 (Amit): after the goodbye, a misheard "Oscar." reopened the call and
    the model never closed it again ("no more questions" got "I won't disturb you", then
    check-ins). Now each caller turn after the goodbye is judged in code."""
    settings = Settings(_env_file=None, idle_checkin_s=0, record_calls=False)
    text_in, speech = TextInput(), TextSpeech(quiet_s=0.3)
    session = CallSession(
        borrower=BorrowerRepository().get("B001"), settings=settings, today=TODAY,
        input_processor=text_in, output_processor=speech, turn_strategies=ExternalUserTurnStrategies(),
        llm=ScriptedLLM(last_question_policy),
        payment_links=MockPaymentLinkService((0.0, 0.0), 0.0, random.Random(0)),
        store=OutcomeStore(tmp_path), write_notes=False, enable_idle=False,
        now_fn=lambda: datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE),
    )
    session.tts_bundle = object()
    run = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        assert await speech.wait_until_done(10)
        for line in ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on the 20th.", "No, that's all. Bye."]:
            await text_in.say(line)
            speech.expect_reply()
            assert await speech.wait_until_done(10)
        assert speech.spoken[-1].text == "Thank you, Rahul. Have a good day!"
        said_before = len(speech.spoken)
        await text_in.say("Oscar.")  # noise heard as a word, after the whole goodbye played
        await asyncio.wait_for(session.finished.wait(), 10)
        assert len(speech.spoken) == said_before  # the goodbye was heard: nothing more said
    finally:
        await session.worker.cancel(reason="test cleanup")
        await asyncio.wait_for(run, 10)


def test_after_goodbye_heuristic_without_an_llm():
    from lumen_agent.intent import heuristic

    for closing in ["Oscar.", "हां ठीक है, ठीक है मैं कर दूंगा.", "नहीं ठीक है, कोई सवाल नहीं है.", "हां ठीक है, sun लिया तो."]:
        assert heuristic(closing) == "close", closing
    for more in ["Wait, one question.", "लेकिन link कब आएगा?", "What about the late fee?"]:
        assert heuristic(more) == "continue", more


def test_plain_yes_to_the_greeting_is_confirmed_in_code():
    from lumen_agent.intent import is_plain_yes

    names = ["Rahul Sharma", "Rahul", "राहुल शर्मा"]
    for yes in ["Yes.", "हां जी.", "Yes, this is Rahul.", "Haan ji bol raha hoon", "Speaking."]:
        assert is_plain_yes(yes, names), yes
    # Anything else goes to the model: a question, a no, a date, a third party, a bare name.
    for other in ["Yes. Who is this?", "No.", "Yes, it is fourteenth March 1988.", "Hello?", "He is not home.", "Rahul?"]:
        assert not is_plain_yes(other, names), other


async def test_voice_failover_that_would_change_the_persona_ends_with_an_apology(tmp_path):
    """The persona is fixed for the call. If the voice service fails over to a voice that
    would change it, the agent apologises, promises a callback and ends."""
    settings = Settings(_env_file=None, idle_checkin_s=0, record_calls=False)
    text_in, speech = TextInput(), TextSpeech(quiet_s=0.3)
    session = CallSession(
        borrower=BorrowerRepository().get("B001"), settings=settings, today=TODAY,
        input_processor=text_in, output_processor=speech, turn_strategies=ExternalUserTurnStrategies(),
        llm=ScriptedLLM(happy_path_policy),
        payment_links=MockPaymentLinkService((0.0, 0.0), 0.0, random.Random(0)),
        store=OutcomeStore(tmp_path), write_notes=False, enable_idle=False,
        now_fn=lambda: datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE),
    )
    run = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        assert await speech.wait_until_done(10)
        speech.expect_reply()
        await session._end_for_voice_failover()
        await asyncio.wait_for(session.finished.wait(), 10)
        assert speech.spoken[-1].text == "I'm sorry, I'm facing a technical issue. I'll call you back shortly."
        assert session.record.end_reason == "technical_failure"
    finally:
        await session.worker.cancel(reason="test cleanup")
        await asyncio.wait_for(run, 10)


def test_voice_failover_apology_keeps_the_persona():
    from lumen_agent.flow.phrases import phrase

    assert "करूँगी" in phrase("voice_failover", "hi")


def hindi_slip_policy(messages, tools):
    """The model answers in Hindi whatever the caller said (scripted call 2026-12-18)."""
    last = messages[-1]
    if "confirm_identity" in tools and last.get("role") == "user":
        return [("call", "confirm_identity", {"who": "borrower"})]
    if "verify_identity" in tools:
        return [("say", "समझ गई, Rahul जी। आपका date of birth बताइए?")]
    return happy_path_policy(messages, tools)


@pytest.mark.parametrize("caller, expected", [
    ("Yes. Speaking.", "en"),  # the model's slip: the call stays in English
    ("हाँ जी, मैं राहुल बोल रहा हूँ।", "hi"),  # the caller spoke Hindi: the call follows
])
async def test_model_hindi_moves_the_call_only_if_the_caller_spoke_hindi(tmp_path, caller, expected):
    settings = Settings(_env_file=None, idle_checkin_s=0, record_calls=False)
    text_in, speech = TextInput(), TextSpeech(quiet_s=0.3)
    session = CallSession(
        borrower=BorrowerRepository().get("B001"), settings=settings, today=TODAY,
        input_processor=text_in, output_processor=speech, turn_strategies=ExternalUserTurnStrategies(),
        llm=ScriptedLLM(hindi_slip_policy),
        payment_links=MockPaymentLinkService((0.0, 0.0), 0.0, random.Random(0)),
        store=OutcomeStore(tmp_path), write_notes=False, enable_idle=False,
        now_fn=lambda: datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE),
    )
    run = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        assert await speech.wait_until_done(10)
        await text_in.say(caller)
        speech.expect_reply()
        assert await speech.wait_until_done(10)
        assert session.state.language == expected
    finally:
        await session.worker.cancel(reason="test cleanup")
        await asyncio.wait_for(run, 10)


def test_english_persona_block_has_no_hindi():
    from lumen_agent.persona import persona_prompt

    assert not any("ऀ" <= ch <= "ॿ" for ch in persona_prompt("en"))
    assert "a woman" in persona_prompt("en")
    assert "समझ गई" in persona_prompt("hi")
