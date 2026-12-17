import json
from datetime import date

import pytest

from lumen_agent.data import BorrowerRepository
from lumen_agent.flow.state import CallState
from lumen_agent.store import OutcomeStore, ToolCall, Turn


@pytest.fixture
def state():
    return CallState(borrower=BorrowerRepository().get("B001"))


def test_initial_state_is_unverified_no_response(state):
    rec = state.to_outcome()
    assert rec.borrower_id == "B001"
    assert rec.verified is False
    assert rec.outcome == "no_response"
    assert rec.payment_link_sent is False
    assert rec.escalate_to_human is False
    assert rec.promise_to_pay_date is None


def test_record_has_the_briefs_fields(state):
    fields = set(state.to_outcome().model_dump())
    assert {
        "borrower_id", "verified", "outcome", "promise_to_pay_date",
        "payment_link_sent", "escalate_to_human", "notes",
    } <= fields


def test_third_party_and_wrong_number(state):
    state.contact = "third_party"
    state.user_turns = 2
    assert state.outcome() == "third_party"
    state.contact = "wrong_number"
    assert state.outcome() == "wrong_number"


def test_verification_failed_after_two_attempts(state):
    state.contact = "borrower"
    state.verify_attempts = 1
    state.user_turns = 3
    assert state.outcome() == "call_dropped"
    state.verify_attempts = 2
    assert state.outcome() == "verification_failed"


def test_promise_to_pay(state):
    state.verified = True
    state.payment_plan = "promise_to_pay"
    state.payment_date = date(2027, 1, 20)
    state.payment_link_sent = True
    rec = state.to_outcome()
    assert rec.outcome == "promise_to_pay"
    assert rec.promise_to_pay_date == date(2027, 1, 20)
    assert rec.payment_link_sent is True
    assert rec.escalate_to_human is False


def test_hardship_outranks_promise_and_escalates(state):
    state.verified = True
    state.payment_plan = "promise_to_pay"
    state.payment_date = date(2027, 1, 20)
    state.hardship = True
    state.escalate("hardship: lost job")
    rec = state.to_outcome()
    assert rec.outcome == "hardship"
    assert rec.escalate_to_human is True
    assert rec.escalation_reason == "hardship: lost job"
    assert rec.promise_to_pay_date == date(2027, 1, 20)


def test_dispute_outranks_everything(state):
    state.verified = True
    state.hardship = True
    state.dispute = True
    assert state.outcome() == "dispute"


def test_callback_and_stop(state):
    state.callback_at = "2026-12-17T18:00:00+05:30"
    assert state.outcome() == "callback_requested"
    state.callback_at = None
    state.end_reason = "stop_requested"
    assert state.outcome() == "stop_requested"


def test_human_request_alone_is_a_callback_with_escalation(state):
    state.human_requested = True
    rec = state.to_outcome()
    assert rec.outcome == "callback_requested"
    assert rec.escalate_to_human is True


def test_verified_without_intent_is_no_commitment(state):
    state.verified = True
    state.user_turns = 4
    assert state.outcome() == "no_commitment"


def test_languages_used(state):
    state.set_language("hi")
    state.set_language("hinglish")
    state.set_language("hi")
    rec = state.to_outcome()
    assert rec.language_final == "hi"
    assert rec.languages_used == ["en", "hi", "hinglish"]


def test_notes_combine_llm_summary_and_fragments(state):
    state.note("Payment link failed to send.")
    state.note("Payment link failed to send.")
    state.llm_notes = "Borrower will pay after salary."
    assert state.to_outcome().notes == "Borrower will pay after salary. Payment link failed to send."


def test_store_round_trip_and_redaction(tmp_path, state):
    store = OutcomeStore(tmp_path)
    state.verified = True
    state.already_paid = True
    rec = state.to_outcome()
    store.save(
        rec,
        turns=[Turn("agent", "Hello"), Turn("borrower", "fourteenth March eighty-eight")],
        tool_calls=[ToolCall("verify_identity", {"dob": "1988-03-14"}, {"ok": True})],
    )
    assert store.get(rec.call_id) == rec
    import sqlite3

    with sqlite3.connect(store.db_path) as db:
        args = db.execute("SELECT args_json FROM tool_calls").fetchone()[0]
        n_turns = db.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
    assert "1988" not in args
    assert n_turns == 2
    line = json.loads(store.jsonl_path.read_text().splitlines()[0])
    assert line["outcome"] == "already_paid"
    assert len(line["transcript"]) == 2
