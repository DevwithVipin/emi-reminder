"""A small OpenAI-compatible chat client for the simulated borrower and the judge.

Both run on NVIDIA's free API (models from a different family than the agent's LLM) and share
the process-wide NVIDIA rate limiter with the agent's own fallback LLM.
"""

from __future__ import annotations

import asyncio
import re

import httpx

from lumen_agent.services.registry import nvidia_extra
from loguru import logger

from lumen_agent.config import Settings
from lumen_agent.services import rate_limit

NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
RETRY_STATUS = {429, 500, 502, 503, 504}
# Statuses that mean "this key is limited or out of quota": switch key before backing off.
KEY_STATUS = {402, 403, 429}


class LLMClientError(RuntimeError):
    pass


class ChatClient:
    def __init__(self, settings: Settings, model: str, *, temperature: float = 0.7, max_tokens: int = 200,
                 timeout_s: float = 60.0, retries: int = 4, url: str = NVIDIA_URL, provider: str = "nvidia"):
        self._keys = settings.keys(provider)
        if not self._keys:
            raise LLMClientError(f"{provider.upper()}_API_KEY is not set; evals need it for the simulator and judge")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.retries = retries
        self.url = url
        self.provider = provider
        self._key_index = 0

    @property
    def _entry(self) -> str:
        """Rate-limit window name for the key in use: "nvidia", "nvidia#2", ..."""
        return self.provider if self._key_index == 0 else f"{self.provider}#{self._key_index + 1}"

    @property
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._keys[self._key_index]}"}

    def _next_key(self) -> bool:
        """Move to the next key (wrapping round); False when there is only one key."""
        if len(self._keys) < 2:
            return False
        self._key_index = (self._key_index + 1) % len(self._keys)
        logger.warning(f"{self.provider} key {self._key_index or len(self._keys)} limited; using key {self._key_index + 1}")
        return True

    async def chat(self, messages: list[dict], *, temperature: float | None = None,
                   max_tokens: int | None = None, json_mode: bool = False) -> str:
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        # Qwen thinks by default: the thinking can use up max_tokens and leave an empty reply,
        # which the simulator would treat as the borrower hanging up.
        body.update(nvidia_extra(self.model).get("extra_body", {}))
        delay = 2.0
        last: Exception | None = None
        switched = 0
        attempt = 0
        while attempt <= self.retries:
            await rate_limit.acquire(self._entry)
            try:
                async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                    r = await client.post(self.url, headers=self._headers, json=body)
                if r.status_code == 400 and json_mode:
                    # Some models reject response_format; ask in the prompt instead.
                    body.pop("response_format", None)
                    json_mode = False
                    continue
                if r.status_code in KEY_STATUS and switched < len(self._keys) - 1 and self._next_key():
                    # Rate limit or quota on this key: try the next key at once, no back-off.
                    switched += 1
                    continue
                if r.status_code in RETRY_STATUS:
                    raise LLMClientError(f"HTTP {r.status_code}: {r.text[:200]}")
                r.raise_for_status()
                msg = r.json()["choices"][0]["message"]
                return strip_thinking(msg.get("content") or "")
            except (httpx.HTTPError, LLMClientError, KeyError, ValueError) as e:
                last = e
                switched = 0
                attempt += 1
                if attempt <= self.retries:
                    logger.warning(f"{self.model} attempt {attempt} failed: {e!r}; retrying in {delay:.0f}s")
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30.0)
        raise LLMClientError(f"{self.model} failed after {self.retries + 1} attempts: {last!r}")


def strip_thinking(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"^.*?</think>", "", text, flags=re.DOTALL)  # an unopened closing tag
    return text.strip()
