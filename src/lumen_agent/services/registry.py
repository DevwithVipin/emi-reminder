"""Provider registry: builds STT, LLM and TTS services from the configured chains.

- LLM and TTS run behind a ServiceSwitcher with `FailoverOnError`: any provider error
  (rate limit, quota, server, timeout) moves the call to the next provider at once, and the
  failed provider sits out for a cooldown. There is no back-off on a live call.
- STT is chosen once, at call start: the first provider with a key. Flux and the fallbacks
  detect end of turn differently, so swapping mid-call would change turn-taking under the
  caller's feet; a dead STT connection ends the call with the technical-failure line.
- No local models. Pipecat's default end-of-turn strategy loads a local Smart Turn model,
  so turn strategies are always passed explicitly.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from loguru import logger
from pipecat.frames.frames import ErrorFrame
from pipecat.pipeline.llm_switcher import LLMSwitcher
from pipecat.pipeline.service_switcher import ServiceSwitcher, ServiceSwitcherStrategyFailover
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.transcriptions.language import Language
from pipecat.turns.user_start import (
    ExternalUserTurnStartStrategy,
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy, SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import (
    EagerUserTurnStrategies,
    UserTurnStrategies,
)
from pipecat.utils.errors import ErrorCategory

from lumen_agent.config import Settings
from lumen_agent.language import Language as CallLanguage
from lumen_agent.language import tts_language
from lumen_agent.persona import VOICES, voice_matches
from lumen_agent.services import rate_limit

# Which call languages each TTS voice can speak. Hinglish is spoken by the Hindi voice.
TTS_LANGUAGES: dict[str, set[str]] = {
    "cartesia": {"en", "hi"},
    "elevenlabs": {"en", "hi"},
    "sarvam": {"en", "hi"},
    "deepgram": {"en"},
}
LLM_KEYS = {"groq": "groq_api_key", "mistral": "mistral_api_key", "nvidia": "nvidia_api_key", "gemini": "google_api_key"}
TTS_KEYS = {"cartesia": "cartesia_api_key", "elevenlabs": "elevenlabs_api_key", "deepgram": "deepgram_api_key", "sarvam": "sarvam_api_key"}
STT_KEYS = {"deepgram_flux": "deepgram_api_key", "deepgram_nova": "deepgram_api_key", "sarvam": "sarvam_api_key"}

# Flux end-of-turn confidence, and the longest Flux waits after speech before ending the turn
# anyway (its default is 5 s). Measured on synthesised replies (end of speech -> turn stop):
# Hindi at 0.8 took 1.6-3.1 s, at 0.7 1.0-1.8 s; English at 0.7 0.7-0.9 s. Hindi still gets more
# patience than English because Hindi speakers often pause mid-sentence. The English cap was cut
# from 1.2 s to 1.0 s (2026-12-18): it only bounds the slow tail, where Flux stays unsure.
EOT_THRESHOLD = {"en": 0.7, "hi": 0.7}
EOT_TIMEOUT_MS = {"en": 1000, "hi": 1600}


# A key that failed (quota, rate limit) is benched here and later
# calls start on the provider's next key. Keys are held only in memory, never logged.
_benched_keys: dict[str, float] = {}


def bench_key(key: str | None, seconds: float = 600.0) -> None:
    if key:
        _benched_keys[key] = time.monotonic() + seconds


def key_is_benched(key: str) -> bool:
    return _benched_keys.get(key, 0.0) > time.monotonic()


def _usable_key(keys: list[str]) -> str | None:
    now = time.monotonic()
    fresh = [k for k in keys if _benched_keys.get(k, 0.0) <= now]
    return (fresh or keys or [None])[0]


class ProviderConfigError(RuntimeError):
    pass


class FailoverOnError(ServiceSwitcherStrategyFailover):
    """Fail over on any provider error, not only the permanent ones.

    Pipecat's stock failover moves on only when a service marks itself unusable (bad key,
    bad request). On free tiers the common failures are 429s, quota and slow responses,
    which it would keep retrying on the same provider during a live call.
    """

    cooldown_s: float = 60.0
    # A rate limit or exhausted quota rarely clears in a minute: that key sits out longer, here
    # and in the calls that follow (they start on the provider's next key).
    rate_limit_cooldown_s: float = 600.0
    per_minute_cooldown_s: float = 30.0
    _skip = {ErrorCategory.CONTENT_FILTERED, ErrorCategory.APPLICATION}

    async def handle_error(self, error: ErrorFrame) -> FrameProcessor | None:
        failed = error.processor or self._active_service
        others = [s for s in self.usable_services if s is not failed]
        text = str(error.error)
        limited = error.category == ErrorCategory.RATE_LIMIT or any(c in text for c in ("429", "402", "quota"))
        # A per-minute limit (Groq: tokens per minute) clears in seconds; a daily or quota limit doesn't.
        per_minute = limited and any(c in text.lower() for c in ("per minute", "tpm", "rpm"))
        pause = self.per_minute_cooldown_s if per_minute else self.rate_limit_cooldown_s if limited else self.cooldown_s
        if limited:
            bench_key(getattr(failed, "lumen_key", None), pause)
        if failed.is_usable and others and error.category not in self._skip:
            logger.warning(f"{failed.name} failed ({error.category}); failing over for {pause:.0f}s")
            await failed.set_usable(False)
            asyncio.get_running_loop().create_task(self._restore(failed, pause))
        return await super().handle_error(error)

    async def _restore(self, service: FrameProcessor, pause: float) -> None:
        await asyncio.sleep(pause)
        await service.set_usable(True)


def _key(settings: Settings, field: str) -> str | None:
    return settings.secret(field)


def _tag(service, key: str | None):
    """Remember which key a service uses, so a rate limit benches that key (never logged)."""
    service.lumen_key = key
    return service


def base_name(name: str) -> str:
    """"nvidia#2" (the second NVIDIA key) -> "nvidia"."""
    return name.split("#", 1)[0]


def keyed(name: str, settings: Settings, keys: dict[str, str]) -> list[tuple[str, str]]:
    """[(entry name, key)] for each key of a provider: ("nvidia", k1), ("nvidia#2", k2).
    Benched keys (rate-limited in an earlier call) go after the provider's fresh keys."""
    entries = [(name if i == 0 else f"{name}#{i + 1}", k) for i, k in enumerate(settings.keys(keys[name]))]
    now = time.monotonic()
    return sorted(entries, key=lambda e: _benched_keys.get(e[1], 0.0) > now)


# --- LLM -----------------------------------------------------------------------------


def _timed(cls: type, provider: str, timeout_s: float | None) -> type:
    """Subclass an OpenAI-compatible service to respect the provider's rate limit and to
    raise if the first response is slow; the error reaches the switcher, which fails over.
    """

    class Timed(cls):  # type: ignore[misc, valid-type]
        def create_client(self, *args, **kwargs):
            # No hidden retries inside the OpenAI client: a 429 retried with back-off is 2-8 s of
            # silence on a call (Groq's per-minute token limit, measured 2026-12-17). Fail over to
            # the next key or provider at once instead.
            client = super().create_client(*args, **kwargs)
            client.max_retries = 0
            return client

        async def get_chat_completions(self, context):
            await rate_limit.acquire(provider)
            if not timeout_s:
                return await super().get_chat_completions(context)
            return await asyncio.wait_for(super().get_chat_completions(context), timeout=timeout_s)

    Timed.__name__ = cls.__name__
    return Timed


def nvidia_extra(model: str) -> dict:
    """Request fields for NVIDIA-hosted models: Qwen's reasoning is switched off, because
    thinking tokens are silent latency on a voice call (and can use up max_tokens)."""
    if model.startswith("qwen/"):
        return {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    return {}


def make_llm(name: str, settings: Settings, timeout_s: float | None = None, key: str | None = None):
    """`name` may carry a key number ("nvidia#2"); `key` defaults to the provider's first key."""
    entry, name = name, base_name(name)
    key = key or _key(settings, LLM_KEYS[name])
    common = {"temperature": settings.llm_temperature, "max_tokens": settings.llm_max_tokens}
    if name == "groq":
        from pipecat.services.groq.llm import GroqLLMService

        cls = _timed(GroqLLMService, entry, timeout_s)
        # Reasoning tokens are spoken latency: keep them to the minimum.
        return cls(api_key=key, settings=GroqLLMService.Settings(model=settings.groq_model, reasoning_effort="low", **common))
    if name == "mistral":
        from pipecat.services.mistral.llm import MistralLLMService

        cls = _timed(MistralLLMService, entry, timeout_s)
        return cls(api_key=key, settings=MistralLLMService.Settings(model=settings.mistral_model, **common))
    if name == "nvidia":
        from pipecat.services.nvidia.llm import NvidiaLLMService

        cls = _timed(NvidiaLLMService, entry, timeout_s)
        return cls(
            api_key=key,
            settings=NvidiaLLMService.Settings(model=settings.nvidia_model, extra=nvidia_extra(settings.nvidia_model), **common),
        )
    if name == "gemini":
        from pipecat.services.google.llm import GoogleLLMService

        return GoogleLLMService(api_key=key, settings=GoogleLLMService.Settings(model=settings.gemini_model, **common))
    raise ProviderConfigError(f"Unknown LLM provider {name!r}")


def available(chain: list[str], keys: dict[str, str], settings: Settings, kind: str) -> list[str]:
    usable = []
    for name in chain:
        if name not in keys:
            raise ProviderConfigError(f"Unknown {kind} provider {name!r}; choose from {sorted(keys)}")
        if _key(settings, keys[name]):
            usable.append(name)
        else:
            logger.warning(f"Skipping {kind} provider {name}: no {keys[name].upper()} in .env")
    if not usable:
        raise ProviderConfigError(f"No {kind} provider has an API key. Set one of: {', '.join(keys[n].upper() for n in chain)}")
    return usable


def build_llm(settings: Settings) -> tuple[LLMSwitcher, list[str]]:
    """One service per (provider, key): with two NVIDIA keys the chain is nvidia, nvidia#2. A 429
    or quota error on one key fails over to the next for the cooldown, like any provider."""
    entries = [e for n in available(settings.llm_providers, LLM_KEYS, settings, "LLM") for e in keyed(n, settings, LLM_KEYS)]
    names = [e for e, _ in entries]
    llms = [
        _tag(make_llm(
            e,
            settings,
            settings.llm_first_response_timeout_s if i < len(entries) - 1 else settings.llm_last_provider_timeout_s,
            key=k,
        ), k)
        for i, (e, k) in enumerate(entries)
    ]
    switcher = LLMSwitcher(llms=llms, strategy_type=FailoverOnError)
    switcher.strategy.cooldown_s = settings.provider_cooldown_s
    return switcher, names


# --- TTS -----------------------------------------------------------------------------


def _pipecat_language(lang: CallLanguage, provider: str) -> Language:
    code = tts_language(lang)
    if provider == "sarvam":
        return Language.HI_IN if code == "hi" else Language.EN_IN
    return Language.HI if code == "hi" else Language.EN


def _voice(provider: str, configured: str | None, settings: Settings) -> str:
    """The configured voice, or the built-in one of AGENT_GENDER; a configured voice known to be
    of the other gender is refused, so failing over never changes the voice's gender."""
    want = settings.agent_gender
    if not configured:
        return VOICES[provider][want]
    if not voice_matches(configured, want):
        raise ProviderConfigError(f"{provider} voice {configured!r} is not {want} (AGENT_GENDER={want})")
    return configured


def _voice_id(name: str, settings: Settings) -> str | None:
    """The voice a provider will speak with (the persona is derived from it)."""
    name = base_name(name)
    if name in VOICES:
        return _voice(name, getattr(settings, f"{name}_tts_voice"), settings)
    return getattr(settings, f"{name}_voice_id", None)


def make_tts(name: str, settings: Settings, lang: CallLanguage, key: str | None = None):
    name = base_name(name)
    key = key or _key(settings, TTS_KEYS[name])
    language = _pipecat_language(lang, name)
    if name == "cartesia":
        from pipecat.services.cartesia.tts import CartesiaTTSService

        if not settings.cartesia_voice_id:
            raise ProviderConfigError("CARTESIA_VOICE_ID is required (pick a voice that speaks English and Hindi)")
        return CartesiaTTSService(api_key=key, settings=CartesiaTTSService.Settings(voice=settings.cartesia_voice_id, language=language))
    if name == "elevenlabs":
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService

        if not settings.elevenlabs_voice_id:
            raise ProviderConfigError("ELEVENLABS_VOICE_ID is required")
        return ElevenLabsTTSService(
            api_key=key,
            settings=ElevenLabsTTSService.Settings(voice=settings.elevenlabs_voice_id, model=settings.elevenlabs_model, language=language),
        )
    if name == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService

        voice = _voice("deepgram", settings.deepgram_tts_voice, settings)
        return DeepgramTTSService(api_key=key, settings=DeepgramTTSService.Settings(voice=voice))
    if name == "sarvam":
        from lumen_agent.services.sarvam_tts import SentenceFlushSarvamTTS as SarvamTTSService

        # Never Sarvam's default speaker: for bulbul:v3 it is "shubh", a male voice.
        voice = _voice("sarvam", settings.sarvam_tts_voice, settings)
        # The guardrail already releases whole sentences, so Pipecat's own sentence aggregation
        # would only add its lookahead wait (~0.5 s measured on a short first sentence).
        from pipecat.services.tts_service import TextAggregationMode

        return SarvamTTSService(
            api_key=key,
            settings=SarvamTTSService.Settings(voice=voice, language=language),
            text_aggregation_mode=TextAggregationMode.TOKEN,
            trim_silence=settings.tts_trim_silence,
        )
    raise ProviderConfigError(f"Unknown TTS provider {name!r}")


@dataclass
class TTSBundle:
    switcher: ServiceSwitcher
    names: list[str]
    services: list[FrameProcessor]

    def can_speak(self, service: FrameProcessor, lang: CallLanguage) -> bool:
        return tts_language(lang) in TTS_LANGUAGES[base_name(self.name_of(service))] and service.is_usable

    def first_for(self, lang: CallLanguage) -> FrameProcessor | None:
        """The first service in chain order that can speak `lang`."""
        for name, service in zip(self.names, self.services):
            if tts_language(lang) in TTS_LANGUAGES[base_name(name)] and service.is_usable:
                return service
        return None

    def name_of(self, service: FrameProcessor) -> str:
        return self.names[self.services.index(service)]

    def persona_of(self, service: FrameProcessor | None = None):
        """The persona that matches the voice of `service` (default: the active one)."""
        from lumen_agent.persona import persona_for_voice

        service = service or self.switcher.strategy.active_service
        return persona_for_voice(base_name(self.name_of(service)), getattr(service, "lumen_voice", None))


def build_tts(settings: Settings, lang: CallLanguage) -> TTSBundle:
    """The switcher starts on its first service. A call keeps one voice from start to finish, so
    voices that speak both English and Hindi come first: a language switch then never changes the
    speaker. After them, voices that can speak the starting language (a Hindi call must not start
    on Deepgram's English-only voice)."""
    names = []
    services = []
    chain = available(settings.tts_providers, TTS_KEYS, settings, "TTS")
    code = tts_language(lang)
    chain = sorted(chain, key=lambda n: (not {"en", "hi"} <= TTS_LANGUAGES[n], code not in TTS_LANGUAGES[n]))
    # Each key is its own entry right after the provider's first key: the same voice, so a
    # quota error on one key moves to the other key without changing the speaker.
    for name, key in [e for n in chain for e in keyed(n, settings, TTS_KEYS)]:
        try:
            service = _tag(make_tts(name, settings, lang, key=key), key)
            service.lumen_voice = _voice_id(name, settings)
            services.append(service)
            names.append(name)
        except ProviderConfigError as e:
            logger.warning(f"Skipping TTS provider {name}: {e}")
    if not services:
        raise ProviderConfigError("No TTS provider could be configured")
    if not any("hi" in TTS_LANGUAGES[base_name(n)] for n in names):
        logger.warning("No Hindi-capable TTS in the chain: calls switching to Hindi will sound wrong")
    switcher = ServiceSwitcher(services=services, strategy_type=FailoverOnError)
    switcher.strategy.cooldown_s = settings.provider_cooldown_s
    return TTSBundle(switcher, names, services)


# --- STT -----------------------------------------------------------------------------


@dataclass
class STTChoice:
    name: str
    service: FrameProcessor
    turn_strategies: UserTurnStrategies
    key: str | None = field(default=None, repr=False)




def flux_settings_delta(lang: CallLanguage):
    """Settings to apply when the call language changes: hint order and end-of-turn patience."""
    from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

    hints = [Language.EN, Language.HI] if lang == "en" else [Language.HI, Language.EN]
    code = tts_language(lang)
    return DeepgramFluxSTTService.Settings(
        language_hints=hints, eot_threshold=EOT_THRESHOLD[code], eot_timeout_ms=EOT_TIMEOUT_MS[code]
    )


def build_stt(settings: Settings, lang: CallLanguage) -> STTChoice:
    name = available(settings.stt_providers, STT_KEYS, settings, "STT")[0]
    key = _usable_key(settings.keys(STT_KEYS[name]))
    if name == "deepgram_flux":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        delta = flux_settings_delta(lang)
        stt = DeepgramFluxSTTService(
            api_key=key,
            settings=DeepgramFluxSTTService.Settings(
                model="flux-general-multi",
                language_hints=delta.language_hints,
                eot_threshold=delta.eot_threshold,
                eot_timeout_ms=delta.eot_timeout_ms,
                eager_eot_threshold=0.5 if settings.eager_eot else None,
                keyterm=["Lumen Finance", "EMI"],
            ),
            should_interrupt=True,
            enable_eager_end_of_turn=settings.eager_eot,
        )
        # Barge-in: the turn starts (and the agent is cut off) at whichever comes first, Silero VAD
        # hearing speech (~0.2 s, local) or Flux's start of turn. Flux alone waits until it has
        # transcribed something, which made interruptions feel late. Flux still ends the turn.
        # (A minimum-words start rule was tried to ignore backchannels, but it discards short
        # replies like "hello hello" said while agent audio is still playing out, so a real answer
        # is lost. A backchannel now interrupts, and the model is told to carry on: see
        # CallSession._note_interruption.)
        if settings.eager_eot:
            strategies = EagerUserTurnStrategies(enable_interruptions=True)
        else:
            strategies = UserTurnStrategies(
                start=[VADUserTurnStartStrategy(), ExternalUserTurnStartStrategy()],
                stop=[ExternalUserTurnStopStrategy()],
            )
        return STTChoice(name, stt, strategies, key)

    # Fallbacks without semantic end-of-turn: VAD starts the turn, silence ends it. Hindi
    # gets a longer silence window for mid-sentence pauses.
    silence = 1.0 if tts_language(lang) == "hi" else 0.7
    strategies = UserTurnStrategies(
        start=[VADUserTurnStartStrategy(), TranscriptionUserTurnStartStrategy()],
        stop=[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=silence)],
    )
    if name == "deepgram_nova":
        from pipecat.services.deepgram.stt import DeepgramSTTService

        # "multi" is Nova-3's code-switching mode, so a Hinglish caller is still transcribed.
        stt = DeepgramSTTService(api_key=key, settings=DeepgramSTTService.Settings(model="nova-3-general", language="multi"))
        return STTChoice(name, stt, strategies, key)
    if name == "sarvam":
        from pipecat.services.sarvam.stt import SarvamSTTService

        # "codemix" keeps English words in Latin script and Hindi in Devanagari; language is
        # auto-detected.
        stt = SarvamSTTService(api_key=key, mode="codemix", settings=SarvamSTTService.Settings(model="saaras:v4"))
        return STTChoice(name, stt, strategies, key)
    raise ProviderConfigError(f"Unknown STT provider {name!r}")



async def probe_llm_keys(settings: Settings) -> dict[str, int]:
    """Send a 1-token request on every LLM key at server start and bench the ones that are
    rate-limited or out of quota, so the first call of the day doesn't spend 1-2 s finding out.
    (A restart forgets the bench; a live call's first reply took 6 s that way.) Keys are never
    logged; results are by entry name ("nvidia#2")."""
    import httpx

    from lumen_agent.intent import ENDPOINTS

    async def one(entry: str, url: str, model: str, key: str) -> tuple[str, int]:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1,
                          **(nvidia_extra(model).get("extra_body", {}) if entry.startswith("nvidia") else {})},
                )
            if r.status_code in (402, 429):
                bench_key(key)
            return entry, r.status_code
        except Exception:
            return entry, 0

    jobs = []
    for name in settings.llm_providers:
        if name not in ENDPOINTS:
            continue
        url, field_name = ENDPOINTS[name]
        for entry, key in keyed(name, settings, LLM_KEYS):
            jobs.append(one(entry, url, getattr(settings, field_name), key))
    results = dict(await asyncio.gather(*jobs))
    logger.info(f"LLM key check at start: {results} (429/402 benched for 10 min)")
    return results
