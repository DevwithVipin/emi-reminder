"""The free-text `notes` field: one short LLM call after the call has ended.

Runs off the voice path, so its latency doesn't matter. Everything else in the outcome record
comes from CallState; this is the only LLM-written field. If no provider answers, the record
keeps the deterministic note fragments.
"""

from __future__ import annotations

import httpx
from loguru import logger

from lumen_agent.config import Settings
from lumen_agent.flow.state import OutcomeRecord
from lumen_agent.services import rate_limit
from lumen_agent.services.registry import bench_key, key_is_benched, nvidia_extra
from lumen_agent.store import Turn

# OpenAI-compatible endpoints, tried in the order of the configured LLM chain.
ENDPOINTS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "groq_model"),
    "mistral": ("https://api.mistral.ai/v1/chat/completions", "mistral_model"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "nvidia_model"),
}

PROMPT = """Write the notes field for a call-centre record, in English, at most 30 words.
Say what the customer said about paying and anything a colleague following up must know.
Do not include dates of birth, phone digits or anything said to verify identity.
Facts already recorded: outcome={outcome}, promise_to_pay_date={ptp}, escalate={esc}.

Transcript:
{transcript}"""


async def summarize(settings: Settings, record: OutcomeRecord, turns: list[Turn], timeout_s: float = 15.0) -> str | None:
    spoken = [t for t in turns if t.text.strip()]
    if not spoken:
        return None
    transcript = "\n".join(f"{'Agent' if t.speaker == 'agent' else 'Customer'}: {t.text}" for t in spoken)
    prompt = PROMPT.format(
        outcome=record.outcome, ptp=record.promise_to_pay_date, esc=record.escalate_to_human, transcript=transcript
    )
    # Notes are written after the call, so speed doesn't matter: Groq goes last. Its free tier
    # allows 100 requests a day per key and model (checked 2026-12-18), and they are worth more as
    # live replies, where Groq is the fastest provider.
    providers = sorted((n for n in settings.llm_providers if n in ENDPOINTS), key=lambda n: n == "groq")
    attempts = [
        (name if i == 0 else f"{name}#{i + 1}", name, key)
        for name in providers
        for i, key in enumerate(settings.keys(name))
    ]
    # Each key in turn: a 429 or quota error on one key moves on to the next.
    for entry, name, key in attempts:
        if key_is_benched(key):
            continue
        url, model_field = ENDPOINTS[name]
        try:
            await rate_limit.acquire(entry)
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                r = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": getattr(settings, model_field),
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.2,
                        "max_tokens": 120,
                        # Without this, qwen spends the token budget thinking and returns no text.
                        **(nvidia_extra(settings.nvidia_model).get("extra_body", {}) if name == "nvidia" else {}),
                    },
                )
                if r.status_code in (402, 429):
                    bench_key(key)
                r.raise_for_status()
                text = r.json()["choices"][0]["message"]["content"] or ""
                return _clean(text)
        except Exception as e:
            logger.warning(f"Notes via {entry} failed: {type(e).__name__} {getattr(getattr(e, 'response', None), 'status_code', '')}")
    return None


def _clean(text: str) -> str | None:
    import re

    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip().strip('"')
    words = text.split()
    return " ".join(words[:40]) or None
