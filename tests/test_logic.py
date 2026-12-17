import asyncio
import random
from datetime import date, datetime

import pytest

from lumen_agent.config import TIMEZONE
from lumen_agent.data import BorrowerRepository
from lumen_agent.flow.logic import evaluate_callback, evaluate_payment_plan, verify_identity
from lumen_agent.flow.state import CallState
from lumen_agent.speech.dates import time_words
from lumen_agent.tools.payment_link import MockPaymentLinkService, PaymentLinkError

TODAY = date(2027, 1, 10)
REPO = BorrowerRepository()


def state_for(bid: str, lang="en") -> CallState:
    s = CallState(borrower=REPO.get(bid))
    s.set_language(lang)
    return s


# --- verification ---------------------------------------------------------------------


def test_dob_correct():
    s = state_for("B001")
    assert verify_identity(s, dob="1988-03-14").status == "verified"
    assert s.verified and s.contact == "borrower"


def test_last4_correct_ignores_spacing():
    s = state_for("B002")
    assert verify_identity(s, last4="44 17").status == "verified"


def test_wrong_kind_and_invalid_not_counted():
    s = state_for("B001")  # verifies by DOB
    assert verify_identity(s, last4="4217").status == "wrong_kind"
    assert verify_identity(s, dob="1988-13-40").status == "invalid"
    assert verify_identity(s, dob="garbage").status == "invalid"
    assert s.verify_attempts == 0 and not s.verify_readback_used


def test_first_mismatch_is_read_back_not_counted():
    s = state_for("B001")
    r = verify_identity(s, dob="1988-03-15")
    assert r.status == "readback"
    assert r.heard == "the fifteenth of March, nineteen eighty-eight"
    assert s.guard_allow == [r.heard]
    assert s.verify_attempts == 0
    # Corrected after the read-back.
    assert verify_identity(s, dob="1988-03-14").status == "verified"


def test_two_counted_mismatches_lock():
    s = state_for("B002")
    assert verify_identity(s, last4="1111").status == "readback"
    r = verify_identity(s, last4="1111")
    assert r.status == "mismatch" and r.attempts_left == 1
    assert verify_identity(s, last4="2222").status == "locked"
    assert s.verification_failed
    # Even the right answer is refused once locked.
    assert verify_identity(s, last4="4417").status == "locked"
    assert not s.verified
    assert s.to_outcome().outcome == "verification_failed"


def test_hindi_readback():
    s = state_for("B004", "hi")  # verifies by phone last 4 (9021)
    r = verify_identity(s, last4="9024")
    assert r.heard == "नौ शून्य दो चार"


# --- payment plans --------------------------------------------------------------------


def test_plan_on_time_for_upcoming_emi():
    s = state_for("B001")  # due 2027-01-15
    r = evaluate_payment_plan(s, TODAY, "2027-01-14")
    assert r.status == "ok" and r.plan == "will_pay_on_time"
    assert r.spoken_date == "on Thursday, the fourteenth"
    assert s.payment_date == date(2027, 1, 14)


def test_plan_no_date_means_today():
    s = state_for("B001")
    r = evaluate_payment_plan(s, TODAY, None)
    assert r.plan == "will_pay_on_time" and r.pay_date == TODAY and r.spoken_date == "today"


def test_plan_after_due_date_is_ptp():
    s = state_for("B001")
    r = evaluate_payment_plan(s, TODAY, "2027-01-20")
    assert r.plan == "promise_to_pay"
    assert s.to_outcome().outcome == "promise_to_pay"


def test_overdue_paying_today_is_ptp():
    s = state_for("B002")  # overdue
    assert evaluate_payment_plan(s, TODAY, None).plan == "promise_to_pay"


def test_plan_rejects_past_far_and_garbage():
    s = state_for("B001")
    assert evaluate_payment_plan(s, TODAY, "2027-01-09").status == "past"
    assert evaluate_payment_plan(s, TODAY, "2027-02-10").status == "too_far"
    assert evaluate_payment_plan(s, TODAY, "2027-02-09").status == "ok"
    s2 = state_for("B001")
    assert evaluate_payment_plan(s2, TODAY, "next week").status == "invalid"
    assert s2.payment_plan is None


# --- callbacks ------------------------------------------------------------------------

NOW = datetime(2027, 1, 10, 11, 0, tzinfo=TIMEZONE)


def test_callback_ok():
    s = state_for("B001")
    r = evaluate_callback(s, NOW, "2027-01-11T18:00")
    assert r.status == "ok"
    assert r.spoken == "tomorrow at six p.m."
    assert s.callback_at == "2027-01-11T18:00+05:30"


def test_callback_hindi_spoken():
    s = state_for("B003", "hi")
    assert evaluate_callback(s, NOW, "2027-01-11T18:30").spoken == "कल शाम साढ़े छह बजे"


def test_callback_rejections():
    s = state_for("B001")
    assert evaluate_callback(s, NOW, "2027-01-10T09:00").status == "past"
    assert evaluate_callback(s, NOW, "2027-01-11T21:00").status == "outside_hours"
    assert evaluate_callback(s, NOW, "2027-01-11T07:30").status == "outside_hours"
    assert evaluate_callback(s, NOW, "2027-02-11T10:00").status == "too_far"
    assert evaluate_callback(s, NOW, "tomorrow evening").status == "invalid"
    assert s.callback_at is None


@pytest.mark.parametrize(
    "h, m, en, hi",
    [
        (18, 0, "six p.m.", "शाम छह बजे"),
        (10, 30, "ten thirty a.m.", "सुबह साढ़े दस बजे"),
        (14, 30, "two thirty p.m.", "दोपहर ढाई बजे"),
        (13, 30, "one thirty p.m.", "दोपहर डेढ़ बजे"),
        (9, 15, "nine fifteen a.m.", "सुबह सवा नौ बजे"),
        (16, 45, "four forty-five p.m.", "शाम पौने पाँच बजे"),
        (12, 0, "twelve noon", "दोपहर बारह बजे"),
        (11, 5, "eleven oh five a.m.", "सुबह ग्यारह बजकर पाँच मिनट"),
    ],
)
def test_time_words(h, m, en, hi):
    assert time_words(h, m, "en") == en
    assert time_words(h, m, "hi") == hi


# --- payment link ---------------------------------------------------------------------


def test_payment_link_success_and_failure():
    ok = MockPaymentLinkService((0, 0), 0.0, random.Random(1))
    link = asyncio.run(ok.create_and_send("B001", 12500))
    assert link.url.startswith("https://") and link.amount == 12500
    bad = MockPaymentLinkService((0, 0), 1.0, random.Random(1))
    with pytest.raises(PaymentLinkError):
        asyncio.run(bad.create_and_send("B001", 12500))
