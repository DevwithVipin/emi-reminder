"""Dates as a person says them: 'due on the fifth of January', 'पाँच जनवरी को', 'tomorrow'."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from lumen_agent.language import Language
from lumen_agent.speech.numbers import number_hi, ordinal_en, year_words

MONTHS_EN = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
MONTHS_HI = [
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
]
WEEKDAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WEEKDAYS_HI = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]

# Beyond this distance from today the year is said too.
_SAY_YEAR_AFTER_DAYS = 180


def date_words(d: date, lang: Language, with_year: bool = False) -> str:
    """'the fifth of January' / 'पाँच जनवरी' / Hinglish 'fifth January'."""
    if lang == "hi":
        text = f"{number_hi(d.day)} {MONTHS_HI[d.month - 1]}"
        return f"{text} {year_words(d.year, 'hi')}" if with_year else text
    if lang == "hinglish":
        text = f"{ordinal_en(d.day)} {MONTHS_EN[d.month - 1]}"
    else:
        text = f"the {ordinal_en(d.day)} of {MONTHS_EN[d.month - 1]}"
    return f"{text}, {year_words(d.year, 'en')}" if with_year else text


def weekday_words(d: date, lang: Language) -> str:
    """Hinglish keeps English weekday names, as most urban speakers do."""
    return WEEKDAYS_HI[d.weekday()] if lang == "hi" else WEEKDAYS_EN[d.weekday()]


def when(d: date, today: date, lang: Language) -> str:
    """An adverbial phrase for d, relative to today.

    English fits after 'due' or 'pay': 'today', 'tomorrow', 'on Friday, the eighteenth',
    'on the fifth of January'. Hindi and Hinglish end in 'को' where a postposition is needed:
    'आज', 'कल', 'शुक्रवार, अठारह दिसंबर को', 'fifth January को'. Within the coming week the
    weekday is named with the date, never alone ('this Friday' is ambiguous six days out).
    """
    delta = (d - today).days
    if delta == 0:
        return "आज" if lang != "en" else "today"
    if delta in (1, -1):
        # Hindi uses 'कल' for both; the verb tense around it disambiguates.
        return "कल" if lang != "en" else ("tomorrow" if delta == 1 else "yesterday")
    with_year = abs(delta) > _SAY_YEAR_AFTER_DAYS
    if 2 <= delta <= 6:
        day = weekday_words(d, lang)
        if lang == "en":
            return f"on {day}, the {ordinal_en(d.day)}"
        return f"{day}, {date_words(d, lang)} को"
    if lang == "en":
        return f"on {date_words(d, lang, with_year)}"
    return f"{date_words(d, lang, with_year)} को"


def dob_words(d: date, lang: Language) -> str:
    """Date of birth read-back: 'the fourteenth of March, nineteen eighty-eight'."""
    if lang == "hi":
        return f"{date_words(d, 'hi')}, {year_words(d.year, 'hi')}"
    return f"{date_words(d, lang)}, {year_words(d.year, 'en')}"


def calendar_hint(today: date, days: int = 31) -> str:
    """A compact calendar for the LLM so it never has to do weekday arithmetic itself.

    One line per month ("2026-12: 18 Fri (today, aaj), 19 Sat (tomorrow, kal), ..."): the model
    builds the ISO date from the month and the day. Used when the borrower says 'next Friday'
    or 'agle mahine ki paanch'. About a quarter of the size of one line per day.
    """
    labels = {0: "today, aaj", 1: "tomorrow, kal", 2: "day after tomorrow, parso", 3: "tarso"}
    months: dict[str, list[str]] = {}
    for offset in range(days + 1):
        d = today + timedelta(days=offset)
        label = f" ({labels[offset]})" if offset in labels else ""
        months.setdefault(f"{d.year}-{d.month:02d}", []).append(f"{d.day} {WEEKDAYS_EN[d.weekday()][:3]}{label}")
    return "\n".join(f"{m}: {', '.join(v)}" for m, v in months.items())


def _hour12(h: int) -> int:
    return h % 12 or 12


def time_words(hour: int, minute: int, lang: Language) -> str:
    """18:00 -> 'six p.m.' / 'शाम छह बजे'; 10:30 -> 'ten thirty a.m.' / 'सुबह साढ़े दस बजे'."""
    from lumen_agent.speech.numbers import number_en

    if lang == "hi" or lang == "hinglish":
        part = "सुबह" if 4 <= hour < 12 else "दोपहर" if hour < 16 else "शाम" if hour < 20 else "रात"
        h = _hour12(hour)
        nxt = _hour12(hour + 1)
        if minute == 0:
            spoken = f"{number_hi(h)} बजे"
        elif minute == 30:
            spoken = {1: "डेढ़ बजे", 2: "ढाई बजे"}.get(h, f"साढ़े {number_hi(h)} बजे")
        elif minute == 15:
            spoken = f"सवा {number_hi(h)} बजे"
        elif minute == 45:
            spoken = f"पौने {number_hi(nxt)} बजे"
        else:
            spoken = f"{number_hi(h)} बजकर {number_hi(minute)} मिनट"
        return f"{part} {spoken}"
    suffix = "a.m." if hour < 12 else "p.m."
    if hour == 12 and minute == 0:
        return "twelve noon"
    if minute == 0:
        return f"{number_en(_hour12(hour))} {suffix}"
    mins = f"oh {number_en(minute)}" if minute < 10 else number_en(minute)
    return f"{number_en(_hour12(hour))} {mins} {suffix}"


def datetime_words(dt: datetime, today: date, lang: Language) -> str:
    """'tomorrow at six p.m.' / 'कल शाम छह बजे'."""
    day = when(dt.date(), today, lang)
    t = time_words(dt.hour, dt.minute, lang)
    if lang == "en":
        return f"{day} at {t}"
    # Hindi/Hinglish: 'कल शाम छह बजे', 'बीस जनवरी को शाम छह बजे'
    return f"{day} {t}"
