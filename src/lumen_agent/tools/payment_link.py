"""Mock payment-link service with realistic latency and injectable failures.

Latency (0.8–3.5 s by default) is there to prove the agent fills the wait instead of leaving
dead air; the failure rate (0 in demos, raised in evals) proves it recovers gracefully.
"""

from __future__ import annotations

import asyncio
import random
import secrets
from dataclasses import dataclass


class PaymentLinkError(Exception):
    pass


@dataclass(frozen=True)
class PaymentLink:
    url: str
    channel: str  # how it was delivered
    amount: int


class MockPaymentLinkService:
    def __init__(
        self,
        latency_range_s: tuple[float, float] = (0.8, 3.5),
        failure_rate: float = 0.0,
        rng: random.Random | None = None,
    ):
        self.latency_range_s = latency_range_s
        self.failure_rate = failure_rate
        self.rng = rng or random.Random()
        self.sent: list[tuple[str, PaymentLink]] = []

    async def create_and_send(self, borrower_id: str, amount: int) -> PaymentLink:
        await asyncio.sleep(self.rng.uniform(*self.latency_range_s))
        if self.rng.random() < self.failure_rate:
            raise PaymentLinkError("payment gateway timeout (injected)")
        link = PaymentLink(
            url=f"https://pay.lumenfinance.example/l/{secrets.token_urlsafe(6)}",
            channel="sms_and_whatsapp",
            amount=amount,
        )
        self.sent.append((borrower_id, link))
        return link
