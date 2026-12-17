"""Runtime configuration, read from environment variables and `.env`.

Every provider is chosen by configuration, so the demo setup (Groq + Cartesia)
and the development setup (Mistral + Deepgram) are the same code.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TIMEZONE = ZoneInfo("Asia/Kolkata")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Provider chains: the first entry is primary, the rest are fallbacks.
    stt_chain: str = "deepgram_flux,deepgram_nova,sarvam"
    llm_chain: str = "mistral,nvidia"
    # The agent's LLM chain in evals. Kept apart from LLM_CHAIN so live calls (Groq) and eval runs
    # (NVIDIA) draw on different free quotas. --llm-chain overrides it.
    eval_llm_chain: str = "nvidia"
    # Deepgram Aura is English-only: Hindi turns are routed to the first Hindi-capable entry.
    tts_chain: str = "deepgram,elevenlabs,sarvam"
    eager_eot: bool = False
    # A provider that hasn't started answering within this time is skipped for the next one
    # (not applied to the last provider in the chain, which has nowhere to fall back to).
    llm_first_response_timeout_s: float = 2.0
    # The last provider has nowhere to fail over to, but a hung request must still end
    # (the session then retries once and closes politely) instead of leaving dead air.
    llm_last_provider_timeout_s: float = 8.0
    # Seconds a failed provider sits out before it may be used again.
    provider_cooldown_s: float = 60.0

    # Keys (SecretStr so they never show up in logs or reprs).
    deepgram_api_key: SecretStr | None = None
    cartesia_api_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None
    sarvam_api_key: SecretStr | None = None
    mistral_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    nvidia_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None

    # Models and voices.
    mistral_model: str = "mistral-small-latest"
    groq_model: str = "openai/gpt-oss-120b"
    # Checked 2026-12-16: glm-5.3-flash hung (> 25 s); qwen4 with thinking off answered a tool
    # call correctly in 0.7 s.
    nvidia_model: str = "qwen/qwen4-35b-a3b"
    gemini_model: str = "gemini-3.6-flash"
    cartesia_voice_id: str | None = None
    elevenlabs_voice_id: str | None = None
    elevenlabs_model: str = "eleven_flash_v2_5"
    # One gender for the persona's name, Hindi grammar and every TTS voice (see persona.py).
    agent_gender: Literal["female", "male"] = "female"
    # None: the built-in voice of AGENT_GENDER (persona.VOICES). A configured voice known to be
    # of the other gender is refused, so a failover never changes the agent's voice gender.
    deepgram_tts_voice: str | None = None
    sarvam_tts_voice: str | None = None

    # Evals: simulated borrower and judge (NVIDIA's OpenAI-compatible API).
    sim_model: str = "qwen/qwen4-35b-a3b"
    judge_model: str = "moonshotai/kimi-k3.1-pro"

    # Behaviour.
    lumen_today: date | None = None
    payment_link_failure_rate: float = 0.0
    payment_link_latency_ms: str = "800,3500"
    idle_checkin_s: float = 7.0
    # Seconds without a reply starting after the caller finished before a short holding line
    # ("जी, एक सेकंड।"). Above the measured p90 (2.2 s) so a normal reply never gets one. 0 = off.
    thinking_filler_s: float = 2.5
    # Still no reply: a second holding line, then an apology and a callback promise instead of
    # more silence (live call 2026-12-18: 14 s from the only provider left).
    thinking_second_s: float = 8.0
    thinking_give_up_s: float = 16.0
    idle_hangup_s: float = 12.0
    # A second check-in in the same call waits this much longer: callers who went quiet once
    # are usually thinking or looking something up, not gone.
    idle_repeat_extra_s: float = 4.0
    llm_temperature: float = 0.3
    llm_max_tokens: int = 150
    record_calls: bool = True
    # Cut Sarvam's leading silence (0.15-0.8 s per sentence). Off only to measure the difference.
    tts_trim_silence: bool = True
    host: str = "127.0.0.1"
    port: int = 7860

    @field_validator("lumen_today", mode="before")
    @classmethod
    def _empty_date_is_none(cls, value):
        return value or None

    @staticmethod
    def _split(chain: str) -> list[str]:
        return [item.strip() for item in chain.split(",") if item.strip()]

    @property
    def stt_providers(self) -> list[str]:
        return self._split(self.stt_chain)

    @property
    def llm_providers(self) -> list[str]:
        return self._split(self.llm_chain)

    @property
    def tts_providers(self) -> list[str]:
        return self._split(self.tts_chain)

    @property
    def payment_link_latency_range(self) -> tuple[float, float]:
        low, high = (int(part) for part in self.payment_link_latency_ms.split(","))
        return low / 1000, high / 1000

    def keys(self, name: str) -> list[str]:
        """Every key for a provider, in order: GROQ_API_KEY, then GROQ_API_KEY1, GROQ_API_KEY2, ...
        (environment first, then .env). Duplicates and blank or "#..." placeholders are dropped.
        When one key is rate-limited or out of quota, callers move on to the next."""
        field = name if name.endswith("_api_key") else f"{name}_api_key"
        found: list[str] = []
        value: SecretStr | None = getattr(self, field, None)
        if value:
            found.append(value.get_secret_value())
        numbered = _numbered_keys(field.upper(), self.model_config.get("env_file"), self._env_file_override)
        for key in numbered:
            if key not in found:
                found.append(key)
        return [k for k in found if k.strip() and not k.lstrip().startswith("#")]

    def secret(self, name: str) -> str | None:
        """secret("groq") or secret("groq_api_key") -> the first key, or None if unset."""
        keys = self.keys(name)
        return keys[0] if keys else None

    _env_file_override: object = "default"

    def __init__(self, **values):
        override = values.get("_env_file", "default")
        super().__init__(**values)
        object.__setattr__(self, "_env_file_override", override)


def _numbered_keys(prefix: str, default_env_file, override) -> list[str]:
    """Values of PREFIX1..PREFIX9 from the environment and the .env file (never logged)."""
    env_file = default_env_file if override == "default" else override
    file_values: dict[str, str | None] = {}
    if env_file and Path(env_file).exists():
        from dotenv import dotenv_values

        file_values = dotenv_values(env_file)
    out = []
    for i in range(1, 10):
        name = f"{prefix}{i}"
        value = os.environ.get(name) or file_values.get(name)
        if value:
            out.append(value.strip())
    return out


@lru_cache
def get_settings() -> Settings:
    return Settings()


def today(settings: Settings | None = None) -> date:
    """'Today' in Asia/Kolkata, or the pinned LUMEN_TODAY date."""
    pinned = (settings or get_settings()).lumen_today
    if pinned:
        return pinned
    return datetime.now(TIMEZONE).date()


def now() -> datetime:
    return datetime.now(TIMEZONE)


DATA_DIR = PROJECT_ROOT / "data"
RUNS_DIR = Path(os.environ.get("LUMEN_RUNS_DIR", PROJECT_ROOT / "runs"))
