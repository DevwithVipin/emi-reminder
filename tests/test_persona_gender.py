"""One gender for the whole call: every voice a failover can reach, and the agent's own verbs."""

import pytest

from lumen_agent import persona
from lumen_agent.persona import KNOWN_VOICE_GENDER, agree_grammar
from lumen_agent.services.registry import build_tts
from tests.test_registry import settings


@pytest.fixture(autouse=True)
def _reset():
    yield
    persona.set_gender(None)


@pytest.mark.parametrize("gender", ["female", "male"])
@pytest.mark.parametrize("lang", ["en", "hi", "hinglish"])
def test_every_voice_a_failover_can_reach_has_the_persona_gender(gender, lang):
    bundle = build_tts(settings(tts_chain="sarvam,deepgram", agent_gender=gender), lang)
    assert len(bundle.services) == 2
    for service in bundle.services:
        assert KNOWN_VOICE_GENDER[service._settings.voice] == gender


@pytest.mark.parametrize(
    "text, female, male",
    [
        ("मैं अभी link भेज रहा हूँ।", "मैं अभी link भेज रही हूँ।", "मैं अभी link भेज रहा हूँ।"),
        ("मैं मदद कर सकती हूं।", "मैं मदद कर सकती हूं।", "मैं मदद कर सकता हूं।"),
        ("मैं कल call करूँगा।", "मैं कल call करूँगी।", "मैं कल call करूँगा।"),
        ("मैं भेजूंगी", "मैं भेजूंगी", "मैं भेजूंगा"),
        ("Main link bhej raha hoon.", "Main link bhej rahi hoon.", "Main link bhej raha hoon."),
        ("Main call karungi.", "Main call karungi.", "Main call karunga."),
    ],
)
def test_agent_verbs_follow_the_persona(text, female, male):
    persona.set_gender("female")
    assert agree_grammar(text) == female
    persona.set_gender("male")
    assert agree_grammar(text) == male


@pytest.mark.parametrize("text", ["आप कर रहे हैं?", "वो घर पर नहीं रहा है।", "वो करेगा।", "आप देख सकते हैं।", "Rahul ji ghar par nahi raha."])
def test_other_peoples_verbs_are_left_alone(text):
    for g in ("female", "male"):
        persona.set_gender(g)
        assert agree_grammar(text) == text


def test_closing_prompt_fits_the_goodbye_to_the_call():
    from lumen_agent.flow.prompts import closing_task

    task = closing_task("completed", [], "hi")
    assert "shared a difficulty" in task and "good news" in task and "Don't add wishes nobody asked for" in task
