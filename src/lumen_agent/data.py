"""Mock borrower data and the repository that serves it."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from lumen_agent.config import DATA_DIR


class Borrower(BaseModel):
    borrower_id: str
    full_name: str
    first_name: str
    full_name_hi: str
    dob: date
    phone_last4: str = Field(pattern=r"^\d{4}$")
    verification_method: Literal["dob", "phone_last4"]
    loan_type: str
    loan_type_hi: str
    loan_id_masked: str
    emi_amount: int = Field(gt=0)
    due_offset_days: int
    overdue_amount: int = Field(ge=0)
    preferred_language: Literal["en", "hi"]

    def due_date(self, today: date) -> date:
        return today + timedelta(days=self.due_offset_days)

    def days_overdue(self, today: date) -> int:
        return max(0, (today - self.due_date(today)).days)

    def is_overdue(self, today: date) -> bool:
        return self.days_overdue(today) > 0

    def amount_to_collect(self, today: date) -> int:
        """What the reminder is about: the overdue amount, or the upcoming EMI."""
        return self.overdue_amount if self.is_overdue(today) else self.emi_amount

    def snapshot(self, today: date) -> dict:
        """The dataset as of `today`, with concrete dates (for display and logs)."""
        return {
            "borrower_id": self.borrower_id,
            "name": self.full_name,
            "loan_type": self.loan_type,
            "emi_amount": self.emi_amount,
            "due_date": self.due_date(today).isoformat(),
            "days_overdue": self.days_overdue(today),
            "overdue_amount": self.overdue_amount if self.is_overdue(today) else 0,
            "preferred_language": self.preferred_language,
            "verification_method": self.verification_method,
        }


class BorrowerRepository:
    def __init__(self, path: Path = DATA_DIR / "borrowers.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        self._borrowers = {
            record["borrower_id"]: Borrower.model_validate(record) for record in raw["borrowers"]
        }

    def get(self, borrower_id: str) -> Borrower:
        try:
            return self._borrowers[borrower_id]
        except KeyError:
            raise KeyError(f"Unknown borrower_id: {borrower_id}") from None

    def all(self) -> list[Borrower]:
        return list(self._borrowers.values())
