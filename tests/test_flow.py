from pipecat.flows import NO_RESPONSE
"""Flow handlers and node configs, exercised without an LLM."""

import json
import random
from datetime import date, datetime

import pytest
from pipecat.frames.frames import TTSSpeakFrame

from lumen_agent.config import TIMEZONE
from lumen_agent.data import BorrowerRepository
from lumen_agent.flow.nodes import CallFlow
from lumen_agent.flow.phrases import PHRASES, greeting
from lumen_agent.flow.state import CallState
from lumen_agent.guardrails.filter import filter_sentence
from lumen_agent.tools.payment_link import MockPaymentLinkService

TODAY = date(2027, 1, 10)
NOW = datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE)
REPO = BorrowerRepository()


class FakeWorker:
    def __init__(self):
        self.frames = []

    async def queue_frame(self, frame):
        self.frames.append(frame)


class FakeFlowManager:
    def __init__(self, node="greeting"):
        self.worker = FakeWorker()
        self.current_node = node


def make_flow(bid="B001", failure_rate=0.0, **kw) -> tuple[CallFlow, FakeFlowManager]:
    state = CallState(borrower=REPO.get(bid))
    links = MockPaymentLinkService((0.0, 0.0), failure_rate, random.Random(0))
    flow = CallFlow(state, TODAY, links, now_fn=lambda: NOW, **kw)
    flow.initial_node()
    return flow, FakeFlowManager()


def tool(node, name):
    for f in node["functions"]:
        if f.name == name:
            return f
    raise KeyError(name)


def node_text(node) -> str:
    return json.dumps(
        {"role": node.get("role_message"), "tasks": node["task_messages"], "pre": node.get("pre_actions")},
        ensure_ascii=False,
    )


async def answer(flow, verify, args, fm):
    """The caller answers (a user turn), then the model calls verify_identity."""
    flow.state.user_turns += 1
    return await verify.handler(args, fm)


def global_tool(flow, name):
    return next(f for f in flow.global_functions() if f.name == name)


# --- disclosure is structural ---------------------------------------------------------

@pytest.mark.parametrize("bid", [b.borrower_id for b in REPO.all()])
def test_pre_verification_nodes_hold_no_loan_facts(bid):
    flow, _ = make_flow(bid)
    b = flow.b
    secrets = [str(b.emi_amount), b.loan_type, b.loan_type_hi, b.loan_id_masked[-4:]]
    if b.overdue_amount:
        secrets.append(str(b.overdue_amount))
    for node in [flow.greeting_node(first=True), flow.verify_node(), flow.third_party_node(), flow.callback_node()]:
        text = node_text(node)
        for secret in secrets:
            assert secret not in text, (node["name"], secret)
    # ...but the discuss node has them, as ready-to-say words.
    assert "twelve thousand five hundred rupees" in node_text(flow.discuss_node()) or bid != "B001"


def test_greeting_uses_preferred_language():
    flow, _ = make_flow("B003")  # prefers Hindi
    assert flow.state.language == "hi"
    pre = flow.greeting_node(first=True)["pre_actions"][0]
    assert pre["type"] == "tts_say" and "अमित वर्मा जी" in pre["text"]
    flow_en, _ = make_flow("B001")
    assert flow_en.greeting_node(first=True)["pre_actions"][0]["text"].startswith("Hello, this is Asha")


@pytest.mark.parametrize("lang", ["en", "hi", "hinglish"])
def test_scripted_lines_pass_the_pre_verification_filter(lang):
    lines = [greeting(b, lang) for b in REPO.all()] + [v[lang] for v in PHRASES.values()]
    for line in lines:
        for sentence in line.replace("?", "?|").replace("।", "।|").replace(". ", ".|").split("|"):
            if sentence.strip():
                r = filter_sentence(sentence.strip(), verified=False, lang=lang)
                assert r.blocks == [], (sentence, r.blocks)


def test_only_the_method_on_record_is_asked():
    flow, _ = make_flow("B001")  # dob
    assert list(tool(flow.verify_node(), "verify_identity").properties) == ["dob"]
    flow2, _ = make_flow("B002")  # phone
    assert list(tool(flow2.verify_node(), "verify_identity").properties) == ["last4"]


# --- transitions ----------------------------------------------------------------------


async def test_confirm_identity_routes():
    flow, fm = make_flow()
    confirm = tool(flow.greeting_node(), "confirm_identity")
    _, nxt = await confirm.handler({"who": "borrower"}, fm)
    assert nxt["name"] == "verify"
    _, nxt = await confirm.handler({"who": "third_party"}, fm)
    assert nxt["name"] == "third_party" and flow.state.contact == "third_party"
    _, nxt = await confirm.handler({"who": "busy"}, fm)
    assert nxt["name"] == "callback"
    _, nxt = await confirm.handler({"who": "wrong_number"}, fm)
    assert nxt["name"] == "wrong_number"
    assert nxt["pre_actions"][0]["type"] == "end_conversation"
    assert flow.state.to_outcome().outcome == "wrong_number"


async def test_verify_readback_then_success_goes_to_discuss():
    flow, fm = make_flow()
    verify = tool(flow.verify_node(), "verify_identity")
    res, nxt = await answer(flow, verify, {"dob": "1988-03-15"}, fm)
    assert res["status"] == "not_matched_yet" and nxt is None
    assert "the fifteenth of March, nineteen eighty-eight" in res["instruction"]
    res, nxt = await answer(flow, verify, {"dob": "1988-03-14"}, fm)
    assert res["status"] == "verified" and nxt["name"] == "discuss"
    # The tool log never keeps the read-back.
    assert flow.tool_calls[0].result == {"status": "not_matched_yet"}
    assert flow.tool_calls[0].redacted_args() == {"dob": "<redacted>"}


async def test_verify_lockout_closes_without_details():
    flow, fm = make_flow("B002")
    verify = tool(flow.verify_node(), "verify_identity")
    await answer(flow, verify, {"last4": "1111"}, fm)
    await answer(flow, verify, {"last4": "1111"}, fm)
    res, nxt = await answer(flow, verify, {"last4": "2222"}, fm)
    assert res["status"] == "failed" and nxt["name"] == "close_unverified"
    assert flow.state.to_outcome().outcome == "verification_failed"


# --- discuss tools --------------------------------------------------------------------


async def verified_flow(bid="B001", **kw):
    flow, fm = make_flow(bid, **kw)
    flow.state.verified = True
    flow.state.contact = "borrower"
    fm.current_node = "discuss"
    return flow, fm, flow.discuss_node()


async def test_payment_plan_and_link_with_fillers():
    flow, fm, node = await verified_flow()
    res, _ = await tool(node, "record_payment_plan").handler({"pay_date": "2027-01-20"}, fm)
    assert res["status"] == "recorded" and res["plan"] == "promise_to_pay"
    assert "on the twentieth of January" in res["instruction"]
    assert "offer to send a payment link" in res["instruction"]
    res, _ = await tool(node, "send_payment_link").handler({}, fm)
    assert res["status"] == "sent"
    fillers = [f for f in fm.worker.frames if isinstance(f, TTSSpeakFrame)]
    assert fillers and fillers[0].text == PHRASES["filler_link"]["en"]
    assert fillers[0].append_to_context is False
    res, _ = await tool(node, "send_payment_link").handler({}, fm)
    assert res["status"] == "already_sent"
    rec = flow.state.to_outcome()
    assert rec.outcome == "promise_to_pay" and rec.payment_link_sent
    assert rec.promise_to_pay_date == date(2027, 1, 20)


async def test_slow_link_plays_second_filler():
    flow, fm, node = await verified_flow(slow_filler_after_s=0.05)
    flow.payment_links.latency_range_s = (0.2, 0.2)
    await tool(node, "send_payment_link").handler({}, fm)
    texts = [f.text for f in fm.worker.frames if isinstance(f, TTSSpeakFrame)]
    assert texts == [PHRASES["filler_link"]["en"], PHRASES["filler_link_slow"]["en"]]


async def test_link_failure_recovers_then_gives_up():
    flow, fm, node = await verified_flow(failure_rate=1.0)
    send = tool(node, "send_payment_link")
    res, _ = await send.handler({}, fm)
    assert res["status"] == "failed" and "try once more" in res["instruction"]
    res, _ = await send.handler({}, fm)
    assert res["status"] == "failed"
    res, _ = await send.handler({}, fm)
    assert res["status"] == "unavailable"
    rec = flow.state.to_outcome()
    assert rec.payment_link_sent is False and "Payment link failed" in rec.notes


async def test_hardship_and_dispute_escalate():
    flow, fm, node = await verified_flow()
    await tool(node, "report_hardship").handler({"summary": "lost job"}, fm)
    rec = flow.state.to_outcome()
    assert rec.outcome == "hardship" and rec.escalate_to_human and "lost job" in rec.escalation_reason
    await tool(node, "raise_dispute").handler({"kind": "amount_wrong", "summary": "says EMI is 10000"}, fm)
    assert flow.state.to_outcome().outcome == "dispute"


async def test_already_paid():
    flow, fm, node = await verified_flow()
    await tool(node, "mark_already_paid").handler({"paid_on": "2027-01-08", "method": "UPI"}, fm)
    rec = flow.state.to_outcome()
    assert rec.outcome == "already_paid"
    assert "on 2027-01-08 via UPI" in rec.notes


async def test_far_plan_rejected():
    flow, fm, node = await verified_flow()
    res, _ = await tool(node, "record_payment_plan").handler({"pay_date": "2027-03-01"}, fm)
    assert res["status"] == "rejected" and "report_hardship" in res["instruction"]
    assert flow.state.payment_plan is None


# --- global functions -----------------------------------------------------------------


async def test_end_call_reasons():
    flow, fm = make_flow()
    res, nxt = await global_tool(flow, "end_call").handler({"reason": "stop_requested"}, fm)
    # The session (not the node) hangs up, once the goodbye has played.
    assert nxt["name"] == "closing" and "post_actions" not in nxt
    assert flow.state.to_outcome().outcome == "stop_requested"
    flow2, fm2 = make_flow()
    await global_tool(flow2, "end_call").handler({"reason": "refused_verification"}, fm2)
    assert flow2.state.to_outcome().outcome == "verification_failed"


async def test_closing_summarises_the_plan():
    flow, fm, node = await verified_flow()
    await tool(node, "record_payment_plan").handler({"pay_date": "2027-01-20"}, fm)
    flow.state.user_turns += 1  # "No, that's all."
    _, nxt = await global_tool(flow, "end_call").handler({"reason": "completed"}, fm)
    assert "on the twentieth of January" in nxt["task_messages"][0]["content"]


async def test_end_call_right_after_the_link_closes_the_call():
    # The goodbye is spoken in full and the caller can still speak after it (CallSession), so
    # there is no "wait for the caller" refusal that made the model talk about its rules.
    flow, fm, node = await verified_flow()
    res, _ = await tool(node, "send_payment_link").handler({}, fm)
    assert "end_call" in res["instruction"] and "anything else" in res["instruction"]
    _, nxt = await global_tool(flow, "end_call").handler({"reason": "completed"}, fm)
    assert nxt["name"] == "closing"


async def test_callback():
    flow, fm = make_flow()
    flow.state.last_user_text = "Call me tomorrow at six in the evening."
    res, _ = await global_tool(flow, "schedule_callback").handler({"when": "2027-01-11T18:00"}, fm)
    assert res["status"] == "scheduled" and "tomorrow at six p.m." in res["instruction"]
    assert flow.state.to_outcome().outcome == "callback_requested"
    res, _ = await global_tool(flow, "schedule_callback").handler({"when": "2027-01-11T22:00"}, fm)
    assert res["status"] == "rejected"


async def test_request_human():
    flow, fm = make_flow()
    await global_tool(flow, "request_human").handler({"reason": "wants manager"}, fm)
    assert flow.state.to_outcome().escalate_to_human


async def test_switch_language_rebuilds_current_node():
    changed = []

    async def on_change(lang):
        changed.append(lang)

    flow, fm, _ = await verified_flow(on_language_change=on_change)
    res, nxt = await global_tool(flow, "switch_language").handler({"language": "hi"}, fm)
    assert res["status"] == "switched" and changed == ["hi"]
    assert nxt["name"] == "discuss"
    text = node_text(nxt)
    assert "बारह हज़ार पाँच सौ रुपये" in text and "changed language" in text
    assert "Devanagari" in nxt["role_message"]
    res, nxt = await global_tool(flow, "switch_language").handler({"language": "hi"}, fm)
    assert res["status"] == "unchanged" and nxt is None
    assert flow.state.to_outcome().languages_used == ["en", "hi"]


async def test_handler_exception_becomes_safe_result():
    flow, fm = make_flow()

    async def boom(args, fm):
        raise RuntimeError("db down")

    t = flow._tool("x", "x", {}, [], boom)
    res = await t.handler({}, fm)
    assert res["status"] == "error"
    assert flow.tool_calls[-1].error


async def test_escalation_asks_for_a_callback_time_and_the_call_goes_on():
    flow, fm = make_flow()
    flow.state.verified = True
    node = flow.discuss_node()
    res, _ = await tool(node, "report_hardship").handler({"summary": "medical bills"}, fm)
    flow.state.last_user_text = "Tomorrow at eleven is fine."
    assert "schedule_callback" in res["instruction"]
    res, _ = await global_tool(flow, "schedule_callback").handler({"when": "2027-01-11T18:00"}, fm)
    assert "carry on" in res["instruction"] and "end_call" not in res["instruction"]
    rec = flow.state.to_outcome()
    assert rec.outcome == "hardship" and rec.escalate_to_human and rec.callback_at.startswith("2027-01-11T18:00")
    res, _ = await global_tool(flow, "request_human").handler({"reason": "manager"}, fm)
    assert "schedule_callback" in res["instruction"]


def test_prompts_against_loops_and_for_language_mirroring():
    from lumen_agent.flow import prompts

    flow, _ = make_flow("B001")
    verify = node_text(flow.verify_node())
    assert "only once" in verify and "doubt the call is genuine" in verify
    assert "Never repeat your previous sentence word for word" in verify  # role message
    assert "follows the caller's language automatically" in verify
    assert "If the caller interrupts you" in verify
    assert "in Hinglish" in prompts.closing_task("completed", [], "hinglish")
    flow.state.set_language("hinglish")
    hinglish = node_text(flow.discuss_node(resumed=True))
    assert "Never answer in plain English sentences" in hinglish
    assert "every reply after it must be in Hinglish" in hinglish


def test_overdue_reminder_asks_for_a_date_not_soon():
    flow, _ = make_flow("B002")  # overdue
    flow.state.verified = True
    text = node_text(flow.discuss_node())
    assert "by which date they can make the payment" in text and "payment soon" not in text


def test_male_persona_changes_name_and_hindi_grammar():
    from lumen_agent import persona
    from lumen_agent.guardrails.filter import SAFE_LINES

    persona.set_gender("male")
    try:
        b = REPO.get("B003")
        assert greeting(b, "hi").startswith("नमस्ते, मैं Lumen Finance से आदित्य बोल रहा हूँ।")
        assert "कर पाया" in PHRASES["close_unverified"]["hi"]
        assert SAFE_LINES["empty"]["hi"] == "मैं समझ रहा हूँ।"
        flow, _ = make_flow("B003")
        text = node_text(flow.verify_node())
        assert "You are Aditya" in text and "masculine" in text and "feminine" not in text
    finally:
        persona.set_gender(None)
    assert "बोल रही हूँ" in greeting(REPO.get("B003"), "hi")


async def test_verify_refuses_an_answer_the_caller_never_gave():
    """The model once called verify_identity with the prompt's example value right after asking."""
    flow, fm = make_flow("B001")
    verify = tool(flow.verify_node(), "verify_identity")
    res, nxt = await verify.handler({"dob": "1988-03-14"}, fm)  # correct value, but nobody said it
    assert res["status"] == "not_answered" and nxt is None and not flow.state.verified
    res, nxt = await answer(flow, verify, {"dob": "1988-03-14"}, fm)
    assert res["status"] == "verified" and nxt["name"] == "discuss"


def test_verify_prompt_examples_are_nobodys_real_answer():
    for b in REPO.all():
        text = prompts_verify(b)
        assert b.dob.isoformat() not in text and b.phone_last4 not in text


def prompts_verify(b):
    from lumen_agent.flow import prompts

    return prompts.verify_task(b)


async def test_callback_needs_a_time_from_the_caller():
    # Eval S17 (2026-12-17): the model booked "tomorrow at ten" when the caller had only asked
    # who was calling.
    flow, fm = make_flow()
    flow.state.last_user_text = "Yes, this is Arjun. Who's this exactly?"
    res, _ = await global_tool(flow, "schedule_callback").handler({"when": "2027-01-11T10:00"}, fm)
    assert res["status"] == "not_answered"
    assert flow.state.callback_at is None


async def test_end_call_waits_when_the_agent_just_asked_a_question():
    # Eval S17 run 1 (2026-12-17): "Shall I send a payment link?" and, in the same breath, goodbye.
    flow, fm, node = await verified_flow()
    flow.said_this_response = lambda: "Noted. Shall I send a payment link to your phone? "
    res, nxt = await global_tool(flow, "end_call").handler({"reason": "completed"}, fm)
    assert res["status"] == "not_yet" and nxt is NO_RESPONSE
    flow.said_this_response = lambda: "I've sent the link to your phone. "
    _, nxt = await global_tool(flow, "end_call").handler({"reason": "completed"}, fm)
    assert nxt["name"] == "closing"
