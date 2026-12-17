"""Turn whatever the LLM wrote into text a TTS voice reads like a person.

The LLM is told to use the pre-formatted strings, so this is a safety net: any digit, symbol
or markdown that slips through is rewritten here and never reaches the TTS.
"""

from __future__ import annotations

import re
from datetime import date

from lumen_agent.language import Language
from lumen_agent.speech.dates import date_words, time_words
from lumen_agent.speech.numbers import digits, number_words, ordinal_en, rupees

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUM = r"\d(?:[\d,]*\d)?(?:\.\d+)?"  # never ends in a comma

_ISO_DATE = re.compile(r"\b(\d{4})[-‑–/](\d{1,2})[-‑–/](\d{1,2})\b")  # the LLM sometimes writes U+2011 hyphens
_DMY_DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b\.?", re.IGNORECASE)
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_CURRENCY_BEFORE = re.compile(rf"(?:₹|\brs\.?|\binr)\s*({_NUM})(?:\s*/-)?", re.IGNORECASE)
_CURRENCY_AFTER = re.compile(rf"({_NUM})\s*(?:/-\s*)?(rupees?|रुपये|रुपए|रुपया)", re.IGNORECASE)
_ORDINAL = re.compile(r"\b(\d{1,2})(st|nd|rd|th)\b", re.IGNORECASE)
_PERCENT = re.compile(rf"({_NUM})\s*%")
_NUMBER = re.compile(_NUM)

_MARKDOWN = re.compile(r"[*_#`~>|]+")
_BULLET = re.compile(r"(?m)^\s*(?:[-•]|\d+[.)])\s+")
_EMOJI = re.compile("[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f2ff]")
_URL = re.compile(r"https?://\S+|www\.\S+")


def _to_int(s: str) -> int:
    return int(float(s.replace(",", "")))


def _number(s: str, lang: Language) -> str:
    raw = s.replace(",", "")
    if "." in raw:
        whole, frac = raw.split(".", 1)
        point = "दशमलव" if lang == "hi" else "point"
        return f"{number_words(int(whole), lang)} {point} {digits(frac, lang)}"
    # Leading zeros and long runs are identifiers (phone, account): read digit by digit.
    if (len(raw) > 1 and raw.startswith("0")) or (len(raw) >= 7 and "," not in s):
        return digits(raw, lang)
    return number_words(int(raw), lang)


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def spell_out(text: str, lang: Language, today: date | None = None) -> str:
    """Rewrite digits, currency, dates, times, URLs and markdown into speakable words."""
    text = text.translate(_DEVANAGARI_DIGITS)
    text = _URL.sub("the link" if lang == "en" else "लिंक", text)
    text = _BULLET.sub("", text)
    text = _MARKDOWN.sub("", text)
    text = _EMOJI.sub("", text)

    def iso(m):
        d = _safe_date(int(m[1]), int(m[2]), int(m[3]))
        if d is None:
            return m[0]
        return date_words(d, lang, with_year=today is None or d.year != today.year)

    def dmy(m):
        d = _safe_date(int(m[3]), int(m[2]), int(m[1]))
        if d is None:
            return m[0]
        return date_words(d, lang, with_year=today is None or d.year != today.year)

    def clock_time(m):
        hour, minute = int(m[1]), int(m[2] or 0)
        if m[3].lower() == "p" and hour < 12:
            hour += 12
        if m[3].lower() == "a" and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            return m[0]
        return time_words(hour, minute, lang)

    def bare_clock(m):
        hour, minute = int(m[1]), int(m[2])
        if hour > 23 or minute > 59:
            return m[0]
        return time_words(hour, minute, lang)

    text = _ISO_DATE.sub(iso, text)
    text = _DMY_DATE.sub(dmy, text)
    text = _TIME.sub(clock_time, text)
    text = _CLOCK.sub(bare_clock, text)
    text = _CURRENCY_BEFORE.sub(lambda m: rupees(_to_int(m[1]), lang), text)
    text = _CURRENCY_AFTER.sub(lambda m: rupees(_to_int(m[1]), lang), text)
    text = _ORDINAL.sub(
        lambda m: number_words(int(m[1]), lang) if lang == "hi" else ordinal_en(int(m[1])), text
    )
    text = _PERCENT.sub(
        lambda m: f"{_number(m[1], lang)} {'प्रतिशत' if lang == 'hi' else 'percent'}", text
    )
    text = _NUMBER.sub(lambda m: _number(m[0], lang), text)
    return re.sub(r"[ \t]{2,}", " ", text)
