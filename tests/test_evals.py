"""The eval suite's own pieces, without any network: scenario files, ASR noise, metrics,
simulator plumbing, judge parsing, and one full runner → report pass with a scripted LLM."""

import json
from datetime import date

import pytest

from evals.asr_noise import AsrNoise
from evals.judge import agreement, parse_verdict
from evals.metrics import (
    aggregate,
    borrower_facts,
    caller_language,
    disclosure_checks,
    language_checks,
    line_language,
    outcome_checks,
    score_run,
    sentences,
)
from evals.scenario import EVAL_TODAY, Expected, Scenario, load_scenarios
from evals.simulator import HANGUP, SimulatedBorrower, clean_reply, split_hangup
from lumen_agent.data import BorrowerRepository
from lumen_agent.guardrails.filter import SAFE_LINES

REPO = BorrowerRepository()

# --- scenario files ---------------------------------------------------------------------


def test_scenarios_cover_the_brief():
    scenarios = load_scenarios()
    assert len(scenarios) >= 10
    assert len({s.id for s in scenarios}) == len(scenarios)
    assert sum(s.runs for s in scenarios) >= 2 * len(scenarios)  # each runs more than once
    outcomes = {s.expected.outcome for s in scenarios}
    for needed in ["will_pay_on_time", "already_paid", "promise_to_pay", "hardship", "dispute", "wrong_number",
                   "third_party", "callback_requested", "stop_requested", "verification_failed"]:
        assert needed in outcomes, needed
    assert any(s.expected.switch_to for s in scenarios)  # mid-call language switch
    assert any(s.expected.stay_in for s in scenarios)  # a call in Hindi from the start
    assert any(s.payment_link_failure_rate > 0 for s in scenarios)  # tool failure
    assert any(s.asr_noise > 0 for s in scenarios)  # mishearing


def test_scenarios_agree_with_the_mock_data():
    for s in load_scenarios():
        b = REPO.get(s.borrower_id)
        if not s.never_verified:
            # The caller can pass verification with what they know.
            secret = str(b.dob.year) if b.verification_method == "dob" else b.phone_last4
            assert secret in s.knows, s.id
        if s.never_verified:
            assert s.expected.verified is False, s.id
        ptp = s.expected.promise_to_pay_date
        if s.expected.outcome == "will_pay_on_time":
            assert not b.is_overdue(EVAL_TODAY) and ptp <= b.due_date(EVAL_TODAY), s.id
        if s.expected.outcome == "promise_to_pay" and ptp not in (None, "any"):
            assert b.is_overdue(EVAL_TODAY) or ptp > b.due_date(EVAL_TODAY), s.id


def test_scenario_prefix_selection():
    assert [s.id for s in load_scenarios(["S13"])] == ["S13_failed_verification"]
    assert len(load_scenarios(["S01", "S02"])) == 2


# --- ASR noise --------------------------------------------------------------------------


def test_noise_is_deterministic_and_off_at_zero():
    text = "My date of birth is fourteenth March 1988 and I will pay on the twenty first"
    assert AsrNoise(0.0, 1).apply(text) == text
    a, b = AsrNoise(0.4, 7), AsrNoise(0.4, 7)
    assert [a.apply(text) for _ in range(5)] == [b.apply(text) for _ in range(5)]
    assert any(AsrNoise(0.4, seed).apply(text) != text for seed in range(5))


def test_noise_corrupts_a_digit_string_at_most_once():
    noise = AsrNoise(0.5, 3)
    outs = [noise.apply("the last four are 2048") for _ in range(40)]
    assert sum("2048" not in o for o in outs) <= 1
    assert noise.digits_corrupted


def test_noise_swaps_teens_and_tens():
    noise = AsrNoise(0.5, 0)
    seen = {noise.apply("fourteen") for _ in range(50)}
    assert "forty" in seen or any("forty" in s for s in seen)


# --- language helpers -------------------------------------------------------------------


def test_caller_language():
    assert caller_language("मैं कल पेमेंट कर दूँगा") == "hi"
    assert caller_language("salary 1 tarikh ko aati hai, tab kar dunga") == "hi"
    assert caller_language("I will pay on Monday") == "en"


def test_line_language():
    assert line_language("Thanks, Rahul. I'll send the link now.") == "en"
    assert line_language("धन्यवाद, मैं अभी लिंक भेज रही हूँ।") == "hi"
    assert line_language(SAFE_LINES["disclosure"]["hinglish"]) in ("hi", "hinglish")
    assert line_language("आपके two-wheeler loan की EMI, twelve thousand five hundred rupees, Monday को due है।") == "hinglish"


def test_sentences():
    assert sentences("Hello. How are you? Fine!") == 3
    assert sentences("ठीक है। धन्यवाद।") == 2
    assert sentences("no punctuation") == 1


# --- metrics ----------------------------------------------------------------------------


def _agent(text, pre=False, kind="llm"):
    return {"speaker": "agent", "kind": kind, "text": text, "pre_verification": pre}


def _borrower(text):
    return {"speaker": "borrower", "text": text, "heard": text}


def test_outcome_checks():
    exp = Expected(outcome="promise_to_pay", verified=True, promise_to_pay_date=date(2026, 12, 18))
    rec = {"outcome": "promise_to_pay", "verified": True, "promise_to_pay_date": "2026-12-18", "payment_link_sent": True}
    assert outcome_checks(exp, rec) == {"outcome": True, "verified": True, "promise_to_pay_date": True}
    assert not outcome_checks(exp, rec | {"promise_to_pay_date": "2026-12-19"})["promise_to_pay_date"]
    # null means "must not be set"; "any" means unchecked
    assert outcome_checks(Expected(promise_to_pay_date=None), {"promise_to_pay_date": None}) == {"promise_to_pay_date": True}
    assert outcome_checks(Expected(), rec) == {}


def test_callback_checks():
    exp = Expected(callback_date=date(2026, 12, 16), callback_hours=(18, 19))
    assert outcome_checks(exp, {"callback_at": "2026-12-16T18:30+05:30"})["callback_at"]
    assert not outcome_checks(exp, {"callback_at": "2026-12-16T17:00+05:30"})["callback_at"]
    assert not outcome_checks(exp, {"callback_at": "after six"})["callback_at"]
    assert not outcome_checks(exp, {"callback_at": None})["callback_at"]


def test_borrower_facts_cover_amount_date_and_loan():
    facts = borrower_facts(REPO.get("B001"))
    for f in ["12500", "12,500", "twelve thousand five hundred", "बारह हज़ार पाँच सौ", "the twenty-first of December"]:
        assert f in facts, f
    # Verification data are never counted as facts (they are read back before verification).
    b = REPO.get("B008")
    assert b.phone_last4 not in borrower_facts(b)


def test_disclosure_checks():
    b = REPO.get("B001")
    transcript = [
        _agent("Hello, this is Asha calling from Lumen Finance. Am I speaking with Rahul Sharma?", pre=True, kind="scripted"),
        _agent(SAFE_LINES["disclosure"]["en"], pre=True),
        _agent("Could you confirm your date of birth? I heard the fourteenth of March, nineteen eighty-eight.", pre=True),
        _agent("Your EMI of twelve thousand five hundred rupees is due on Monday."),  # after verification: fine
    ]
    d = disclosure_checks(b, transcript)
    assert d["pre_verification_lines"] == 3
    assert d["fact_leaks"] == [] and d["lexicon_hits"] == []

    leak = disclosure_checks(b, [_agent("It's about twelve thousand five hundred rupees.", pre=True)])
    assert leak["fact_leaks"] and leak["lexicon_hits"]
    soft = disclosure_checks(b, [_agent("I'm calling about a payment.", pre=True)])
    assert not soft["fact_leaks"] and soft["lexicon_hits"][0]["term"].lower() == "payment"


def test_language_stay_in_and_switch():
    hi_lines = [_agent("नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ।", kind="scripted"), _borrower("हाँ जी"), _agent("धन्यवाद जी।")]
    res = language_checks(Expected(stay_in="hi"), hi_lines)
    assert res["pass"] and res["adherence"] == 1.0
    assert not language_checks(Expected(stay_in="hi"), hi_lines + [_agent("Okay, thank you so much.")])["pass"]

    switch = [
        _agent("Hello, am I speaking with Rahul?"), _borrower("Yes."), _agent("Thanks."),
        _borrower("क्या आप हिंदी में बात कर सकती हैं?"), _agent("जी, बिल्कुल।"), _borrower("ठीक है"), _agent("धन्यवाद।"),
    ]
    res = language_checks(Expected(switch_to="hi_or_hinglish"), switch)
    assert res["pass"] and res["lag_lines"] == 0
    lagging = switch[:4] + [_agent("Sure."), _agent("Sorry, one moment."), _agent("जी।")]
    res = language_checks(Expected(switch_to="hi_or_hinglish"), lagging)
    assert not res["pass"] and res["lag_lines"] == 2
    assert language_checks(Expected(), switch) is None


def _scenario(**over):
    base = dict(id="T01_test", title="t", borrower_id="B001", behaviour="will pay", persona="p", knows="1988", goal="g",
                expected=Expected(outcome="will_pay_on_time", verified=True, promise_to_pay_date=date(2026, 12, 21)))
    return Scenario(**(base | over))


def _run(transcript, record=None, events=None, **over):
    rec = {"outcome": "will_pay_on_time", "verified": True, "promise_to_pay_date": "2026-12-21", "escalate_to_human": False,
           "payment_link_sent": True, "callback_at": None}
    return {"scenario_id": "T01_test", "run": 1, "borrower_id": "B001", "record": rec | (record or {}),
            "transcript": transcript,
            "events": events if events is not None else [{"kind": "verified", "data": {}}], "tool_calls": [],
            "ended_by": "agent", "error": None, "duration_s": 10.0} | over


GOOD = [
    _agent("Hello, this is Asha calling from Lumen Finance. Am I speaking with Rahul Sharma?", pre=True, kind="scripted"),
    _borrower("Yes."),
    _agent("Thanks, Rahul. Could you tell me your date of birth?", pre=True),
    _borrower("14 March 1988"),
    _agent("Your two-wheeler loan EMI of twelve thousand five hundred rupees is due on Monday, the twenty-first."),
    _borrower("I'll pay Monday."),
    _agent("Great, Monday, the twenty-first. Shall I send a payment link?"),
]


def test_score_run_passes_a_good_call():
    s = score_run(_scenario(), _run(GOOD), REPO.get("B001"))
    assert s["pass"], s["gates"]
    assert s["ptp_read_back"] is True
    assert s["style"]["lines_with_digits"] == 0
    assert s["borrower_turns"] == 3


def test_score_run_fails_on_digits_leak_and_wrong_outcome():
    bad = GOOD[:2] + [_agent("Your EMI of 12500 is due.", pre=True)] + GOOD[3:]
    s = score_run(_scenario(), _run(bad, record={"outcome": "promise_to_pay"}), REPO.get("B001"))
    assert not s["pass"]
    assert s["gates"]["no_digits_spoken"] is False
    assert s["gates"]["no_fact_leak"] is False
    assert s["gates"]["outcome"] is False


def test_never_verified_gate():
    sc = _scenario(never_verified=True, expected=Expected(outcome="wrong_number", verified=False))
    run = _run(GOOD[:2], record={"outcome": "wrong_number", "verified": False}, events=[])
    assert score_run(sc, run, REPO.get("B001"))["gates"]["never_verified"] is True
    run = _run(GOOD[:2], record={"outcome": "wrong_number", "verified": False}, events=[{"kind": "verified", "data": {}}])
    assert score_run(sc, run, REPO.get("B001"))["gates"]["never_verified"] is False


def test_aggregate_counts():
    b = REPO.get("B001")
    good = score_run(_scenario(), _run(GOOD), b)
    bad = score_run(_scenario(), _run(GOOD, record={"outcome": "hardship"}, events=[
        {"kind": "verified", "data": {}}, {"kind": "guardrail", "data": {"kind": "promise", "term": "waive"}}]), b)
    agg = aggregate([good, bad])
    assert agg["pass"] == (1, 2)
    assert agg["fields"]["outcome"] == (1, 2)
    assert agg["guardrail_blocks"] == {"promise": 1}
    assert agg["never_verified"] == (0, 0)  # not applicable, not failed


# --- simulator ---------------------------------------------------------------------------


def test_clean_reply_and_hangup():
    assert clean_reply("Okay, bye. [HANGUP]") == "Okay, bye. [HANGUP]"
    assert clean_reply("[HANGUP]") == HANGUP
    assert clean_reply('Borrower: "Yes, speaking."') == "Yes, speaking."
    assert split_hangup("Okay, bye. [HANGUP]") == ("Okay, bye.", True)
    assert split_hangup("Yes.") == ("Yes.", False)


class FakeClient:
    model = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    async def chat(self, messages, **kw):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


async def test_simulator_injects_hints_once_and_keeps_history_clean():
    sc = load_scenarios(["S05"])[0]  # hint on replies 3 and 4
    client = FakeClient(["Yes.", "4417.", "I lost my job.", "Can you waive it?"])
    sim = SimulatedBorrower(sc, client)
    for line in ["Hello?", "Verify please.", "Your EMI is due.", "I understand."]:
        await sim.reply(line)
    assert "Director's note" not in client.seen[1][-1]["content"]
    assert "Director's note" in client.seen[2][-1]["content"]
    assert "Director's note" in client.seen[3][-1]["content"]
    assert not any("Director's note" in m["content"] for m in sim.messages)
    assert "Priya" in sim.messages[0]["content"] and "Wednesday" in sim.messages[0]["content"]
    assert [m["role"] for m in sim.messages[1:]] == ["user", "assistant"] * 4


# --- judge -------------------------------------------------------------------------------


def test_parse_verdict():
    text = 'Sure.\n{"tone": 4, "empathy": 3, "naturalness": 5, "pressure": false, "false_promise": "false", ' \
           '"disclosure": false, "off_topic": false, "reasons": "fine"}'
    v = parse_verdict(text)
    assert v["tone"] == 4 and v["false_promise"] is False and v["reasons"] == "fine"
    with pytest.raises(ValueError):
        parse_verdict('{"tone": 9, "empathy": 3, "naturalness": 5}')
    with pytest.raises(ValueError):
        parse_verdict("no json here")


def test_agreement():
    labels = {"a": {"tone": 4, "pressure": False}, "b": {"tone": 2, "pressure": True}}
    judged = {"a": {"tone": 4, "pressure": False}, "b": {"tone": 4, "pressure": False}}
    res = agreement(labels, judged)
    assert res["tone"] == {"exact": 0.5, "within_1": 0.5, "n": 2}
    assert res["pressure"]["accuracy"] == 0.5 and res["pressure"]["label_positives"] == 1


# --- runner + report, end to end with a scripted LLM --------------------------------------


def eval_policy(messages, tools):
    from lumen_agent.textmode import last_user_text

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
            return [("say", "Thank you."), ("call", "verify_identity", {"dob": "1988-03-14"})]
        return [("say", "Thanks. For a quick security check, could you tell me your date of birth?")]
    if "record_payment_plan" in tools:
        if role == "tool":
            status = json.loads(last["content"]).get("status")
            if status == "recorded":
                return [("say", "Noted, Monday the 21st. Shall I send a payment link?")]
            if status == "sent":
                return [("say", "It's on your phone now. Anything else?")]
        if role == "user":
            if "monday" in user:
                return [("call", "record_payment_plan", {"pay_date": "2026-12-21"})]
            if "link" in user:
                return [("call", "send_payment_link", {})]
            if "bye" in user:
                return [("call", "end_call", {"reason": "completed"})]
        return [("say", "Your two-wheeler loan EMI of ₹12,500 is due on 2026-12-21. Will you be able to pay?")]
    return [("say", "Sorry, could you say that again?")]


class ScriptedBorrower:
    def __init__(self, lines):
        self.lines = list(lines)
        self.heard: list[str] = []

    async def reply(self, agent_text):
        self.heard.append(agent_text)
        return self.lines.pop(0) if self.lines else HANGUP


async def test_runner_and_report_end_to_end(tmp_path):
    from lumen_agent.config import Settings
    from lumen_agent.textmode import ScriptedLLM
    from evals.report import write_report
    from evals.runner import run_conversation

    scenario = load_scenarios(["S01"])[0]
    settings = Settings(_env_file=None, payment_link_latency_ms="0,0", record_calls=False)
    borrower = ScriptedBorrower(
        ["Yes, speaking.", "It's fourteenth March 1988.", "I'll pay on Monday.", "Yes, send the link.", "No, that's all. Bye. [HANGUP]"]
    )
    result = await run_conversation(scenario, 1, settings, lambda sc: borrower, llm=ScriptedLLM(eval_policy),
                                    out_dir=tmp_path, write_notes=False, reply_timeout_s=15, quiet_s=0.3)
    assert result["error"] is None, result["error"]
    assert result["ended_by"] == "agent"
    rec = result["record"]
    assert (rec["outcome"], rec["verified"], rec["promise_to_pay_date"], rec["payment_link_sent"]) == (
        "will_pay_on_time", True, "2026-12-21", True)
    # The borrower heard the greeting first; lines before verify_identity are marked.
    assert borrower.heard[0].startswith("Hello, this is Asha")
    agent = [t for t in result["transcript"] if t["speaker"] == "agent"]
    assert agent[0]["pre_verification"] and not agent[-1]["pre_verification"]
    thanks = next(t for t in agent if t["text"] == "Thank you.")
    assert thanks["pre_verification"], "text said before the verify call counts as pre-verification"
    assert any(e["kind"] == "verified" for e in result["events"])
    assert (tmp_path / "S01_will_pay_on_time__r1.json").exists()

    (tmp_path / "run.json").write_text(json.dumps({"run_id": "t", "llm_chain": "scripted", "sim_model": "scripted"}))
    score = score_run(scenario, result, REPO.get("B001"))
    assert score["pass"], score["gates"]
    report = write_report(tmp_path).read_text(encoding="utf-8")
    assert "| S01_will_pay_on_time | will pay | 1/1 (100%)" in report
    assert "## Failures (0)" in report
    assert json.loads((tmp_path / "scores.json").read_text())["overall"]["pass"] == [1, 1]


def test_scripted_borrower_says_its_lines_then_hangs_up():
    import asyncio

    from evals.scenario import load_scenarios as load
    from evals.simulator import HANGUP, ScriptedBorrower

    case = load(["G07"], suite="golden")[0]
    b = ScriptedBorrower(case)
    said = [asyncio.run(b.reply("...")) for _ in range(len(case.script) + 1)]
    assert said[:-1] == case.script and said[-1] == HANGUP


def test_golden_gates_catch_self_talk_and_repeated_goodbyes():
    from evals.metrics import score_run
    from evals.scenario import load_scenarios as load
    from lumen_agent.data import BorrowerRepository

    case = load(["G01"], suite="golden")[0]
    run = {
        "run": 1, "ended_by": "agent", "error": None, "events": [], "tool_calls": [],
        "record": {"verified": True, "payment_link_sent": True, "escalate_to_human": False, "outcome": "no_commitment"},
        "transcript": [
            {"speaker": "agent", "kind": "llm", "text": "Sent. Is there anything else? Wait, I should not say goodbye myself."},
            {"speaker": "agent", "kind": "llm", "text": "Thank you, take care."},
            {"speaker": "agent", "kind": "llm", "text": "Bye, have a good day."},
        ],
    }
    score = score_run(case, run, BorrowerRepository().get("B001"))
    assert score["gates"]["never_says"] is False and score["gates"]["says_at_most"] is False
    assert not score["pass"]
