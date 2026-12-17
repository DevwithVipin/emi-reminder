"""Deterministic call logic: identity checks and date validation.

Pure functions over CallState, with no Pipecat imports, so they are unit-tested directly and
the Flows handlers stay thin. The LLM extracts values (an ISO date, four digits); Python
decides whether they are acceptable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal

from lumen_agent.config import TIMEZONE
from lumen_agent.flow.state import MAX_VERIFY_ATTEMPTS, CallState
from lumen_agent.speech.dates import datetime_words, dob_words, when
from lumen_agent.speech.numbers import digits

PTP_MAX_DAYS = 30
CALLBACK_MAX_DAYS = 14
# Calling hours for borrower contact (RBI fair practices: 8 a.m. to 7 p.m.).
CALL_HOURS = (time(8, 0), time(19, 0))


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


# --- identity verification ---------------------------------------------------------------

VerifyStatus = Literal["verified", "readback", "mismatch", "locked", "wrong_kind", "invalid"]


@dataclass
class VerifyResult:
    status: VerifyStatus
    # What was heard, in words, for the agent to read back ("the fourteenth of March, ...").
    heard: str = ""
    attempts_left: int = 0


def verify_identity(state: CallState, dob: str | None = None, last4: str | None = None) -> VerifyResult:
    """Check the borrower's answer against the record.

    - Only the method on record is accepted; an answer of the other kind is not counted.
    - A malformed value (not a real date, not four digits) is not counted either.
    - The first mismatch on the call is read back and not counted, because it may be a
      mishearing; after that every mismatch counts. Two counted mismatches lock the call.
    """
    b = state.borrower
    if state.verified:
        return VerifyResult("verified")
    if state.verify_attempts >= MAX_VERIFY_ATTEMPTS:
        return VerifyResult("locked")

    lang = state.language
    if b.verification_method == "dob":
        if dob is None:
            return VerifyResult("wrong_kind", attempts_left=_left(state))
        given = parse_iso_date(dob)
        if given is None or not (1900 <= given.year <= date.today().year):
            return VerifyResult("invalid", attempts_left=_left(state))
        ok = given == b.dob
        heard = dob_words(given, lang)
    else:
        if last4 is None:
            return VerifyResult("wrong_kind", attempts_left=_left(state))
        given_digits = re.sub(r"\D", "", last4)
        if len(given_digits) != 4:
            return VerifyResult("invalid", attempts_left=_left(state))
        ok = given_digits == b.phone_last4
        heard = digits(given_digits, "hi" if lang == "hi" else "en")

    if ok:
        state.verified = True
        state.contact = "borrower"
        return VerifyResult("verified")

    # The agent will read this back; let the disclosure filter pass it ("...उन्नीस सौ...").
    if heard not in state.guard_allow:
        state.guard_allow.append(heard)

    if not state.verify_readback_used:
        state.verify_readback_used = True
        return VerifyResult("readback", heard=heard, attempts_left=_left(state))

    state.verify_attempts += 1
    if state.verify_attempts >= MAX_VERIFY_ATTEMPTS:
        return VerifyResult("locked", heard=heard)
    return VerifyResult("mismatch", heard=heard, attempts_left=_left(state))


def _left(state: CallState) -> int:
    return MAX_VERIFY_ATTEMPTS - state.verify_attempts


# --- payment plans -----------------------------------------------------------------------

PlanStatus = Literal["ok", "invalid", "past", "too_far"]


@dataclass
class PlanResult:
    status: PlanStatus
    plan: Literal["will_pay_on_time", "promise_to_pay"] | None = None
    pay_date: date | None = None
    spoken_date: str = ""


def evaluate_payment_plan(state: CallState, today: date, pay_date: str | None) -> PlanResult:
    """Classify a stated payment date. No date means 'paying now/today'.

    On time = the EMI is not overdue and the date is on or before the due date; anything else
    is a promise to pay. Dates in the past or more than PTP_MAX_DAYS ahead are rejected so the
    agent asks again instead of recording an impossible promise.
    """
    if pay_date is None or not pay_date.strip():
        d = today
    else:
        d = parse_iso_date(pay_date)
        if d is None:
            return PlanResult("invalid")
    if d < today:
        return PlanResult("past", pay_date=d)
    if d > today + timedelta(days=PTP_MAX_DAYS):
        return PlanResult("too_far", pay_date=d)
    b = state.borrower
    on_time = not b.is_overdue(today) and d <= b.due_date(today)
    plan = "will_pay_on_time" if on_time else "promise_to_pay"
    state.payment_plan = plan
    state.payment_date = d
    state.contact = "borrower"
    return PlanResult("ok", plan=plan, pay_date=d, spoken_date=when(d, today, state.language))


# --- callbacks ---------------------------------------------------------------------------

CallbackStatus = Literal["ok", "invalid", "past", "too_far", "outside_hours"]


@dataclass
class CallbackResult:
    status: CallbackStatus
    at: datetime | None = None
    spoken: str = ""


def evaluate_callback(state: CallState, now: datetime, when_iso: str | None) -> CallbackResult:
    """Validate a callback time ('YYYY-MM-DDTHH:MM', IST) and store it if acceptable."""
    if not when_iso:
        return CallbackResult("invalid")
    try:
        at = datetime.fromisoformat(when_iso.strip())
    except ValueError:
        return CallbackResult("invalid")
    at = at.replace(tzinfo=TIMEZONE) if at.tzinfo is None else at.astimezone(TIMEZONE)
    if at <= now:
        return CallbackResult("past", at=at)
    if at > now + timedelta(days=CALLBACK_MAX_DAYS):
        return CallbackResult("too_far", at=at)
    if not (CALL_HOURS[0] <= at.time() <= CALL_HOURS[1]):
        return CallbackResult("outside_hours", at=at)
    state.callback_at = at.isoformat(timespec="minutes")
    return CallbackResult("ok", at=at, spoken=datetime_words(at, now.date(), state.language))
