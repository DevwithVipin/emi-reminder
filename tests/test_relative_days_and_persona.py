from datetime import date

import pytest

from lumen_agent.persona import agree_grammar, set_gender
from lumen_agent.speech.normalize import spell_out
from lumen_agent.speech.numbers import relative_day_offset


@pytest.mark.parametrize("text,days", [
    ("parso kar dunga", 2), ("परसों तक हो जाएगा", 2), ("तरसों", 3), ("narso", 3),
    ("do din baad", 2), ("पाँच दिन बाद", 5), ("in 3 days", 3), ("kal pakka", 1),
    ("day after tomorrow", 2), ("salary aayegi tab", None), ("कोई निश्चित time नहीं है", None),
])
def test_relative_day_offset(text, days):
    assert relative_day_offset(text) == days


def test_female_agent_never_speaks_as_a_man():
    set_gender("female")
    try:
        out = agree_grammar("समझ गया, मोहम्मद जी। मैं आपको एक लिंक भेज देता हूँ। Main bhej deta hoon.")
        assert "समझ गई" in out and "भेज देती हूँ" in out and "deti hoon" in out
        assert agree_grammar("आप करते हैं") == "आप करते हैं"  # the caller's verbs are left alone
    finally:
        set_gender(None)


def test_male_agent_never_speaks_as_a_woman():
    set_gender("male")
    try:
        assert agree_grammar("समझ गई, जी। मैं भेज देती हूँ।") == "समझ गया, जी। मैं भेज देता हूँ।"
    finally:
        set_gender(None)


def test_iso_date_with_unicode_hyphens_is_spoken():
    out = spell_out("जैसे 2026‑12‑18", "hi", today=date(2026, 12, 17))
    assert "2026" not in out and "छब्बीस" not in out and "अठारह" in out


def test_persona_follows_the_voice_per_call():
    import contextvars

    from lumen_agent.flow.prompts import role_message  # noqa: F401
    from lumen_agent.persona import current_persona, gender, persona_for_voice, persona_prompt, use_persona

    def call(voice):
        slot = use_persona(persona_for_voice("sarvam", voice))
        first = (gender(), current_persona().name("hi"), "a woman" in persona_prompt())
        slot.persona = persona_for_voice("sarvam", "priya")  # a failover to a female voice
        return first, gender()

    assert contextvars.copy_context().run(call, "rohan") == (("male", "आदित्य", False), "female")
    assert contextvars.copy_context().run(call, "priya") == (("female", "आशा", True), "female")


@pytest.mark.parametrize("text,year", [
    ("तीस January उन्नीस सौ उन्यासी।", 1979),  # golden G11: the "।" hid the year
    ("उन्नीस सौ उनासी", 1979), ("उन्नीस सौ बानवे।", 1992), ("दो हज़ार पाँच।", 2005),
])
def test_hindi_year_with_sentence_end(text, year):
    from lumen_agent.speech.numbers import spoken_year_hi

    assert spoken_year_hi(text) == year
