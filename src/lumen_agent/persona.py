"""The agent's persona: one gender for the name, the Hindi grammar and every TTS voice.

Hindi marks the speaker's gender in verbs ("बोल रही हूँ" / "बोल रहा हूँ"), so a female name with
a male voice, or a voice that changes gender when a provider fails over, is jarring. Everything
spoken follows `AGENT_GENDER` (default female): fixed lines are written with `{female|male}`
alternatives and rendered here, and each TTS provider is given a voice of the same gender
(see `VOICES` and `services/registry.py`).
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from lumen_agent.language import Language

Gender = Literal["female", "male"]

NAMES: dict[Gender, dict[str, str]] = {
    "female": {"en": "Asha", "hi": "आशा"},
    "male": {"en": "Aditya", "hi": "आदित्य"},
}

# Built-in voices per provider and gender (checked against each API on 2026-12-16).
# Cartesia and ElevenLabs voices are account-specific IDs: set CARTESIA_VOICE_ID /
# ELEVENLABS_VOICE_ID to a voice of the same gender as AGENT_GENDER.
VOICES: dict[str, dict[Gender, str]] = {
    "deepgram": {"female": "aura-2-thalia-en", "male": "aura-2-apollo-en"},
    "sarvam": {"female": "priya", "male": "rohan"},
}
# Known voices' genders, to refuse a configured voice that doesn't match the persona.
KNOWN_VOICE_GENDER: dict[str, Gender] = {
    **{v: "female" for v in ["aura-2-thalia-en", "aura-2-helena-en", "aura-2-andromeda-en", "aura-2-asteria-en",
                            "aura-2-athena-en", "aura-2-luna-en", "aura-2-hera-en"]},
    **{v: "male" for v in ["aura-2-apollo-en", "aura-2-arcas-en", "aura-2-orion-en", "aura-2-zeus-en",
                          "aura-2-atlas-en", "aura-2-hermes-en"]},
    **{v: "female" for v in ["ritu", "priya", "neha", "pooja", "simran", "kavya", "ishita", "shreya", "roopa",
                            "amelia", "sophia", "anushka", "manisha", "vidya", "arya"]},
    **{v: "male" for v in ["aditya", "rahul", "rohan", "amit", "dev", "ratan", "varun", "manan", "sumit", "kabir",
                          "aayan", "shubh", "ashutosh", "advait", "abhilash", "karun", "hitesh"]},
}

_override: Gender | None = None
_ALT = re.compile(r"\{([^{}|]*)\|([^{}|]*)\}")


def set_gender(gender: Gender | None) -> None:
    """Override the configured gender (tests, or a per-process choice)."""
    global _override
    _override = gender


def _configured_gender() -> Gender:
    from lumen_agent.config import get_settings

    return get_settings().agent_gender


@dataclass(frozen=True)
class Persona:
    """Who is speaking on this call, derived from the voice that is actually playing."""

    gender: Gender
    voice: str | None = None
    provider: str | None = None

    def name(self, lang: Language = "en") -> str:
        return NAMES[self.gender]["en" if lang == "en" else "hi"]


def persona_for_voice(provider: str | None, voice: str | None) -> Persona:
    """A known voice decides the gender; an unknown one (account-specific Cartesia/ElevenLabs
    ids) falls back to AGENT_GENDER, which the configured voice is checked against."""
    g = KNOWN_VOICE_GENDER.get((voice or "").lower()) or _configured_gender()
    return Persona(gender=g, voice=voice, provider=provider)


class PersonaSlot:
    """Per-call holder, set once in the call's context so every task of the call sees the same
    persona from the greeting to the goodbye."""

    def __init__(self, persona: Persona):
        self.persona = persona


_slot: ContextVar[PersonaSlot | None] = ContextVar("lumen_persona", default=None)


def use_persona(persona: Persona) -> PersonaSlot:
    """Bind this call's persona; every prompt, fixed phrase and grammar fix reads it."""
    slot = _slot.get()
    if slot is None:
        slot = PersonaSlot(persona)
        _slot.set(slot)
    else:
        slot.persona = persona
    return slot


def current_persona() -> Persona:
    slot = _slot.get()
    if slot is not None:
        return slot.persona
    return Persona(gender=_override or _configured_gender())


def gender() -> Gender:
    if _override:
        return _override
    return current_persona().gender


def persona_prompt(lang: str = "hi") -> str:
    """The persona block injected into every node's role message. On an English call it has no
    Hindi examples: they primed the model to open in Hindi (scripted call 2026-12-18: "Yes.
    Speaking." answered with "समझ गई, Rahul जी…" on an English borrower's call)."""
    p = current_persona()
    if lang == "en":
        who = "a woman" if p.gender == "female" else "a man"
        return (f"Persona: you are {p.name('en')}, {who}, and the caller hears {who}'s voice. Stay this "
                "person for the whole call.")
    if p.gender == "female":
        return (f"Persona: you are {p.name('en')} ({p.name('hi')}), a woman, and the caller hears a woman's voice. "
                "Every word you say about yourself must be feminine: समझ गई, भेज देती हूँ, बोल रही हूँ, कर सकती हूँ, "
                "करूँगी, चाहती हूँ (Hinglish: samajh gayi, bhej deti hoon, karungi). Never "
                "समझ गया, देता हूँ, करूँगा.")
    return (f"Persona: you are {p.name('en')} ({p.name('hi')}), a man, and the caller hears a man's voice. "
            "Every word you say about yourself must be masculine: समझ गया, भेज देता हूँ, बोल रहा हूँ, कर सकता हूँ, "
            "करूँगा, चाहता हूँ (Hinglish: samajh gaya, bhej deta hoon, karunga). Never "
            "समझ गई, देती हूँ, करूँगी.")


def name(lang: Language = "en") -> str:
    return NAMES[gender()]["en" if lang == "en" else "hi"]


def render(text: str) -> str:
    """'{रही|रहा}' → the form for the agent's gender."""
    i = 0 if gender() == "female" else 1
    return _ALT.sub(lambda m: m.group(1 + i), text)


class Gendered(dict):
    """A {language: text} table whose values are rendered for the agent's gender on access."""

    def __getitem__(self, key):
        return render(super().__getitem__(key))

    def get(self, key, default=None):
        return render(super().get(key, default)) if key in self else default

    def values(self):
        return [render(v) for v in super().values()]


def voice_matches(voice: str, want: Gender) -> bool:
    """False only for a voice known to be of the other gender."""
    return KNOWN_VOICE_GENDER.get(voice, want) == want


# First-person verb forms that mark the speaker's gender. Only forms followed by "हूँ" / "hoon"
# (or the first-person future "-ūँगा") are touched, so "आप कर रहे हैं" or "वो कर रहा है"
# stay as they are.
_FORMS = [("रही", "रहा"), ("सकती", "सकता"), ("चुकी", "चुका"), ("गई", "गया"), ("पाई", "पाया")]
_ROMAN = [("rahi", "raha"), ("sakti", "sakta"), ("chuki", "chuka")]
_HOON = r"(\s+(?:हूँ|हूं))"
_HOON_ROMAN = r"(\s+(?:hoon|hun|hu|hoo)\b)"


def agree_grammar(text: str) -> str:
    """Put the agent's own first-person verbs in the persona's gender.

    Prompts ask the LLM for the right forms, but a model (especially one that took over after a
    failover) can still write "मैं link भेज रहा हूँ" for a female agent. Done in code so the words
    always match the voice."""
    female = gender() == "female"
    for f, m in _FORMS:
        src, dst = (m, f) if female else (f, m)
        text = re.sub(rf"(?<![ऀ-ॣ०-ॿ]){src}{_HOON}", rf"{dst}\1", text)
    for f, m in _ROMAN:
        src, dst = (m, f) if female else (f, m)
        text = re.sub(rf"\b{src}{_HOON_ROMAN}", rf"{dst}\1", text, flags=re.IGNORECASE)
    # Habitual "-ता हूँ" / "-ती हूँ" (भेज देता हूँ, चाहता हूँ) on any verb.
    src, dst = ("ता", "ती") if female else ("ती", "ता")
    text = re.sub(rf"([\u0900-\u0963\u0966-\u097F]+){src}{_HOON}", rf"\1{dst}\2", text)
    src, dst = ("ta", "ti") if female else ("ti", "ta")
    text = re.sub(rf"\b(\w+){src}{_HOON_ROMAN}", rf"\1{dst}\2", text, flags=re.IGNORECASE)
    # "समझ गया/गई" said about itself, at the start of a reply or sentence.
    src, dst = ("गया", "गई") if female else ("गई", "गया")
    text = re.sub(rf"(^|[।.!?,]\s*|मैं\s+)(समझ|सुन) {src}(?![\u0900-\u0963\u0966-\u097F])", rf"\1\2 {dst}", text)
    text = re.sub(rf"(^|[.!?,]\s*|main\s+)(samajh|sun) {'gaya' if female else 'gayi'}\b",
                  rf"\1\2 {'gayi' if female else 'gaya'}", text, flags=re.IGNORECASE)
    src, dst = ("गा", "गी") if female else ("गी", "गा")
    # Not followed by another Devanagari letter ("।" and "॥" end a sentence, so they're allowed).
    text = re.sub(rf"([ूु][ँं]){src}(?![ऀ-ॣ०-ॿ])", rf"\1{dst}", text)
    src, dst = ("unga", "ungi") if female else ("ungi", "unga")
    text = re.sub(rf"\b(\w+){src}\b", rf"\1{dst}", text, flags=re.IGNORECASE)
    return repair_phrases(text)


# Set phrases the LLM sometimes garbles. Measured: qwen wrote "कोई बात Arjun, ..." (losing नहीं,
# so it means "some matter, Arjun") in two calls.
_KOI_BAAT = re.compile(r"कोई बात(?!\s*(?:नहीं|नही|है|हो|थी|करनी|करना|करें|बताइए|पूछ))(?=\s*(?:,|।|$|[A-Z]|[\u0900-\u0963\u0966-\u097F]+\s+जी))")


# "कोई बात है," opening a reply is "no problem" with नहीं dropped (golden case G05); a real
# question ("क्या कोई बात है जो...") never starts the sentence with it.
_KOI_BAAT_HAI = re.compile(r"(^|[।.!?]\s+)कोई बात है(?=\s*[,।]|\s+[\u0900-\u0963\u0966-\u097F]+\s+जी|\s+[A-Z])")


def repair_phrases(text: str) -> str:
    text = _KOI_BAAT_HAI.sub(lambda m: m.group(1) + "कोई बात नहीं", text)
    return _KOI_BAAT.sub("कोई बात नहीं,", text).replace("नहीं,,", "नहीं,")
