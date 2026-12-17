"""Registry construction with dummy keys: no network, no calls made."""

import pytest
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.turns.user_stop import SpeechTimeoutUserTurnStopStrategy, TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_start import ExternalUserTurnStartStrategy, VADUserTurnStartStrategy
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy

from lumen_agent.config import Settings
from lumen_agent.services.registry import (
    FailoverOnError,
    ProviderConfigError,
    build_llm,
    build_stt,
    build_tts,
    flux_settings_delta,
)


def settings(**kw) -> Settings:
    base = dict(_env_file=None, deepgram_api_key="x", mistral_api_key="x", nvidia_api_key="x", elevenlabs_api_key="x", elevenlabs_voice_id="v", sarvam_api_key="x")
    base.update(kw)
    return Settings(**base)


def test_secret_lookup_accepts_both_forms():
    s = settings()
    assert s.secret("mistral") == "x" and s.secret("mistral_api_key") == "x"
    assert s.secret("groq") is None


def test_llm_chain_skips_missing_keys_and_uses_failover():
    switcher, names = build_llm(settings(llm_chain="groq,mistral,nvidia"))
    assert names == ["mistral", "nvidia"]
    assert isinstance(switcher.strategy, FailoverOnError)


def test_no_llm_key_is_a_clear_error():
    with pytest.raises(ProviderConfigError, match="MISTRAL_API_KEY"):
        build_llm(settings(mistral_api_key=None, nvidia_api_key=None))


def test_unknown_provider_is_rejected():
    with pytest.raises(ProviderConfigError, match="Unknown"):
        build_llm(settings(llm_chain="openai"))


def test_english_call_starts_on_a_bilingual_voice_so_the_speaker_never_changes():
    bundle = build_tts(settings(), "en")
    assert bundle.names == ["elevenlabs", "sarvam", "deepgram"]
    active = bundle.switcher.strategy.active_service
    assert active is bundle.services[0]
    for lang in ("en", "hi", "hinglish"):
        assert bundle.can_speak(active, lang)


def test_english_only_voice_is_routed_away_from_hindi():
    bundle = build_tts(settings(tts_chain="deepgram,sarvam"), "en")
    deepgram = bundle.services[bundle.names.index("deepgram")]
    assert bundle.names[0] == "sarvam"
    assert not bundle.can_speak(deepgram, "hi")
    assert bundle.name_of(bundle.first_for("hi")) == "sarvam"


def test_hindi_call_starts_on_a_hindi_voice():
    bundle = build_tts(settings(), "hi")
    assert bundle.names == ["elevenlabs", "sarvam", "deepgram"]
    assert bundle.switcher.strategy.active_service is bundle.services[0]


def test_tts_without_voice_id_is_skipped():
    bundle = build_tts(settings(tts_chain="cartesia,deepgram", cartesia_api_key="x"), "en")
    assert bundle.names == ["deepgram"]


def test_flux_is_primary_with_external_turns_and_no_local_model():
    choice = build_stt(settings(), "hi")
    assert choice.name == "deepgram_flux"
    assert isinstance(choice.service, DeepgramFluxSTTService)
    # Barge-in starts on Silero VAD or Flux, whichever is first; Flux ends the turn.
    kinds = [type(x) for x in choice.turn_strategies.start]
    assert kinds == [VADUserTurnStartStrategy, ExternalUserTurnStartStrategy]
    assert all(isinstance(s, ExternalUserTurnStopStrategy) for s in choice.turn_strategies.stop)
    assert not any(isinstance(s, TurnAnalyzerUserTurnStopStrategy) for s in choice.turn_strategies.stop)
    hi, en = flux_settings_delta("hi"), flux_settings_delta("en")
    assert hi.eot_threshold >= en.eot_threshold
    assert hi.eot_timeout_ms > en.eot_timeout_ms  # Hindi speakers pause mid-sentence more
    assert en.eot_timeout_ms <= 1600  # never Flux's 5 s default


def test_fallback_stt_uses_silence_turns():
    choice = build_stt(settings(deepgram_api_key=None), "en")
    assert choice.name == "sarvam"
    assert isinstance(choice.turn_strategies.stop[0], SpeechTimeoutUserTurnStopStrategy)


async def test_failover_on_rate_limit_then_restore():
    from pipecat.frames.frames import ErrorFrame
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.utils.errors import ErrorCategory

    class Svc(FrameProcessor):
        async def queue_frame(self, frame, *a, **k):  # not running in a pipeline here
            pass

    a, b = Svc(name="a"), Svc(name="b")
    strategy = FailoverOnError([a, b])
    strategy.cooldown_s = 0.05
    strategy.rate_limit_cooldown_s = 0.05
    err = ErrorFrame(error="429", category=ErrorCategory.RATE_LIMIT)
    err.processor = a
    switched = await strategy.handle_error(err)
    assert switched is b and strategy.active_service is b
    assert not a.is_usable
    import asyncio

    await asyncio.sleep(0.1)
    assert a.is_usable  # back after the (rate-limit) cooldown


async def test_last_usable_provider_is_never_benched():
    from pipecat.frames.frames import ErrorFrame
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.utils.errors import ErrorCategory

    only = FrameProcessor(name="only")
    strategy = FailoverOnError([only])
    err = ErrorFrame(error="503", category=ErrorCategory.SERVER)
    err.processor = only
    assert await strategy.handle_error(err) is None
    assert only.is_usable


def test_voice_session_assembles_with_real_services():
    """Voice wiring with Flux, a TTS switcher, Silero and the LLM chain; nothing is started."""
    from datetime import date

    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.processors.frame_processor import FrameProcessor

    from lumen_agent.data import BorrowerRepository
    from lumen_agent.pipeline import CallSession

    s = settings()
    b = BorrowerRepository().get("B003")
    stt, tts = build_stt(s, b.preferred_language), build_tts(s, b.preferred_language)
    session = CallSession(
        borrower=b, settings=s, today=date(2027, 1, 10),
        input_processor=FrameProcessor(), output_processor=FrameProcessor(),
        stt=stt, tts=tts, turn_strategies=stt.turn_strategies,
        vad_analyzer=SileroVADAnalyzer(), record_audio=True, write_notes=False,
    )
    assert session.llm_names == ["mistral", "nvidia"]
    assert tts.names[0] != "deepgram"  # Hindi borrower starts on a Hindi voice
    assert session.recorder is not None


def test_every_tts_voice_matches_the_agent_gender():
    from lumen_agent.services.registry import make_tts

    s = settings(tts_chain="deepgram,sarvam", sarvam_api_key="x")
    assert make_tts("deepgram", s, "en")._settings.voice == "aura-2-thalia-en"
    assert make_tts("sarvam", s, "hi")._settings.voice == "priya"  # never Sarvam's default (male) speaker
    m = settings(tts_chain="deepgram,sarvam", sarvam_api_key="x", agent_gender="male")
    assert make_tts("deepgram", m, "en")._settings.voice == "aura-2-apollo-en"
    assert make_tts("sarvam", m, "hi")._settings.voice == "rohan"


def test_a_voice_of_the_other_gender_is_skipped():
    s = settings(tts_chain="deepgram,sarvam", sarvam_api_key="x", sarvam_tts_voice="shubh")  # male
    bundle = build_tts(s, "en")
    assert bundle.names == ["deepgram"]


def test_numbered_keys_become_separate_failover_entries(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("NVIDIA_API_KEY1=k1\nNVIDIA_API_KEY2=k2\nDEEPGRAM_API_KEY1=d1\nDEEPGRAM_API_KEY2=d2\nGROQ_API_KEY=# placeholder\n")
    for name in ("NVIDIA_API_KEY1", "NVIDIA_API_KEY2", "DEEPGRAM_API_KEY1", "DEEPGRAM_API_KEY2", "NVIDIA_API_KEY", "DEEPGRAM_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=env, llm_chain="groq,nvidia", tts_chain="deepgram,sarvam", sarvam_api_key="s")
    assert s.keys("nvidia") == ["k1", "k2"] and s.secret("nvidia") == "k1"
    assert s.keys("groq") == []  # "#..." placeholders are not keys
    switcher, names = build_llm(s)
    assert names == ["nvidia", "nvidia#2"]
    assert isinstance(switcher.strategy, FailoverOnError)
    bundle = build_tts(s, "en")
    assert bundle.names == ["sarvam", "deepgram", "deepgram#2"]
    assert not bundle.can_speak(bundle.services[2], "hi")


def test_stt_moves_to_the_next_key_after_a_failure(tmp_path, monkeypatch):
    from lumen_agent.services import registry

    env = tmp_path / ".env"
    env.write_text("DEEPGRAM_API_KEY1=d1\nDEEPGRAM_API_KEY2=d2\n")
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    monkeypatch.setattr(registry, "_benched_keys", {})
    s = Settings(_env_file=env, nvidia_api_key="x")
    first = build_stt(s, "en")
    assert first.key == "d1"
    registry.bench_key(first.key)
    assert build_stt(s, "en").key == "d2"


def test_rate_limited_llm_key_goes_last_in_later_calls(tmp_path, monkeypatch):
    from lumen_agent.services import registry

    env = tmp_path / ".env"
    env.write_text("NVIDIA_API_KEY1=k1\nNVIDIA_API_KEY2=k2\n")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr(registry, "_benched_keys", {})
    s = Settings(_env_file=env, llm_chain="nvidia")
    registry.bench_key("k1")
    switcher, names = build_llm(s)
    assert names == ["nvidia#2", "nvidia"]
    assert switcher.llms[0].lumen_key == "k2"


def test_model_self_talk_is_detected():
    from lumen_agent.guardrails.processor import is_meta_talk

    assert is_meta_talk("Wait, I should not say goodbye myself.")
    assert is_meta_talk("Let me think about the end_call rule.")
    assert not is_meta_talk("Let me send that link to you now.")
    assert not is_meta_talk("I should have the link with you in a moment.")
