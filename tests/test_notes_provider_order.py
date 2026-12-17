"""Post-call notes go to Groq last: its free tier is 100 requests a day per key and model, and
those are worth more as live replies (2026-12-18: both Groq keys ran out mid-day, and calls fell
back to NVIDIA at about twice the time to first token)."""

import asyncio
from datetime import datetime

from lumen_agent import notes
from lumen_agent.config import Settings
from lumen_agent.flow.state import OutcomeRecord
from lumen_agent.store import Turn


def test_notes_try_every_other_provider_before_groq(monkeypatch):
    urls = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "Will pay on Friday."}}]}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **k):
            urls.append(url)
            return FakeResponse()

    monkeypatch.setattr(notes.httpx, "AsyncClient", FakeClient)
    settings = Settings(_env_file=None, llm_chain="groq,nvidia", groq_api_key="g", nvidia_api_key="n")
    record = OutcomeRecord(
        borrower_id="B001", verified=True, outcome="promise_to_pay", promise_to_pay_date=None,
        payment_link_sent=False, escalate_to_human=False, notes="", call_id="c_x", started_at=datetime.now(),
    )
    text = asyncio.run(notes.summarize(settings, record, [Turn("borrower", "I'll pay Friday")]))
    assert text and urls and "nvidia" in urls[0]
