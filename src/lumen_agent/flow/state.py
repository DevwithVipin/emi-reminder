"""CallState: the single source of truth for what happened on a call.

Tool handlers mutate it; the outcome record is derived from it by ``to_outcome()``. The LLM
never decides the outcome fields; it only writes the free-text summary in ``notes``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from lumen_agent.config import now
from lumen_agent.data import Borrower
from lumen_agent.language import Language

Outcome = Literal[
    "will_pay_on_time",
    "already_paid",
    "promise_to_pay",
    "hardship",
    "dispute",
    "callback_requested",
    "no_commitment",
    "wrong_number",
    "third_party",
    "verification_failed",
    "stop_requested",
    "no_response",
    "call_dropped",
    "technical_failure",
]
Contact = Literal["unknown", "borrower", "third_party", "wrong_number"]
EndReason = Literal[
    "completed", "stop_requested", "no_response", "call_dropped", "technical_failure"
]

MAX_VERIFY_ATTEMPTS = 2


class OutcomeRecord(BaseModel):
    # The fields the brief asks for.
    borrower_id: str
    verified: bool
    outcome: Outcome
    promise_to_pay_date: date | None
    payment_link_sent: bool
    escalate_to_human: bool
    notes: str
    # Operational extras.
    call_id: str
    escalation_reason: str | None = None
    callback_at: str | None = None
    language_final: Language = "en"
    languages_used: list[Language] = Field(default_factory=list)
    end_reason: EndReason = "completed"
    guardrail_blocks: int = 0
    turns: int = 0
    duration_s: float = 0.0
    started_at: datetime


class CallState(BaseModel):
    borrower: Borrower
    call_id: str = Field(default_factory=lambda: f"c_{uuid.uuid4().hex[:12]}")
    started_at: datetime = Field(default_factory=now)
    ended_at: datetime | None = None

    language: Language = "en"
    languages_used: list[Language] = Field(default_factory=list)

    contact: Contact = "unknown"
    verified: bool = False
    verify_attempts: int = 0  # counted mismatches
    verify_readback_used: bool = False  # the one free read-back of a possibly misheard answer
    verification_refused: bool = False

    # Payment intent, set by record_payment_plan / mark_already_paid.
    payment_plan: Literal["will_pay_on_time", "promise_to_pay"] | None = None
    payment_date: date | None = None
    already_paid: bool = False
    paid_on: date | None = None
    payment_link_sent: bool = False
    payment_link_failures: int = 0

    hardship: bool = False
    dispute: bool = False
    human_requested: bool = False
    escalation_reasons: list[str] = Field(default_factory=list)

    callback_at: str | None = None  # ISO datetime or a spoken description ("after 6 pm")

    end_reason: EndReason | None = None
    guardrail_blocks: int = 0
    # Phrases the code asked the agent to say that the disclosure filter must let through,
    # e.g. the read-back of a misheard date of birth ("...nineteen eighty-eight").
    guard_allow: list[str] = Field(default_factory=list)
    user_turns: int = 0
    # The caller's latest words (not stored or logged; used to check what they actually said).
    last_user_text: str = Field(default="", exclude=True, repr=False)
    # The caller's most recent line that contained a date or number, and its turn number.
    date_text: str = Field(default="", exclude=True, repr=False)
    date_turn: int = Field(default=-99, exclude=True, repr=False)
    agent_turns: int = 0
    note_fragments: list[str] = Field(default_factory=list)
    llm_notes: str | None = None

    def model_post_init(self, __context) -> None:
        if not self.languages_used:
            self.languages_used = [self.language]

    # --- mutations used by tools -------------------------------------------------------

    def set_language(self, lang: Language) -> None:
        self.language = lang
        if lang not in self.languages_used:
            self.languages_used.append(lang)

    def escalate(self, reason: str) -> None:
        if reason not in self.escalation_reasons:
            self.escalation_reasons.append(reason)

    def note(self, text: str) -> None:
        if text not in self.note_fragments:
            self.note_fragments.append(text)

    @property
    def verification_failed(self) -> bool:
        return not self.verified and self.verify_attempts >= MAX_VERIFY_ATTEMPTS

    @property
    def escalate_to_human(self) -> bool:
        return self.hardship or self.dispute or self.human_requested

    # --- outcome ------------------------------------------------------------------------

    def outcome(self) -> Outcome:
        """Precedence: what most needs a human's attention wins.

        A borrower in hardship who still promises a date is recorded as `hardship` (with the
        date kept in `promise_to_pay_date`), because the escalation matters more to the team
        than the promise.
        """
        if not self.verified:
            if self.contact == "wrong_number":
                return "wrong_number"
            if self.contact == "third_party":
                return "third_party"
            if self.verification_failed or self.verification_refused:
                return "verification_failed"
        if self.dispute:
            return "dispute"
        if self.hardship:
            return "hardship"
        if self.already_paid:
            return "already_paid"
        if self.payment_plan:
            return self.payment_plan
        if self.callback_at:
            return "callback_requested"
        if self.end_reason in ("stop_requested", "no_response", "technical_failure", "call_dropped"):
            return self.end_reason
        if self.human_requested:
            # Asked for a person before stating any intent: a person will call back.
            return "callback_requested"
        if self.verified:
            # Heard the reminder, ended the call without saying what they'll do.
            return "no_commitment"
        return "no_response" if self.user_turns == 0 else "call_dropped"

    def to_outcome(self) -> OutcomeRecord:
        end = self.ended_at or now()
        notes = " ".join(self.note_fragments)
        if self.llm_notes:
            notes = f"{self.llm_notes.strip()} {notes}".strip()
        return OutcomeRecord(
            borrower_id=self.borrower.borrower_id,
            verified=self.verified,
            outcome=self.outcome(),
            promise_to_pay_date=self.payment_date,
            payment_link_sent=self.payment_link_sent,
            escalate_to_human=self.escalate_to_human,
            notes=notes,
            call_id=self.call_id,
            escalation_reason="; ".join(self.escalation_reasons) or None,
            callback_at=self.callback_at,
            language_final=self.language,
            languages_used=list(self.languages_used),
            end_reason=self.end_reason or "completed",
            guardrail_blocks=self.guardrail_blocks,
            turns=self.user_turns,
            duration_s=round((end - self.started_at).total_seconds(), 1),
            started_at=self.started_at,
        )
