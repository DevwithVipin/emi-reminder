"""Numbers as a person says them, in the Indian system (thousand, lakh, crore).

Written by hand instead of using num2words: English needs lakh/crore grouping without
"and", and Hindi numbers 1–99 are irregular, so they come from a lookup table.
"""

from __future__ import annotations

import re

from lumen_agent.language import Language

_ONES_EN = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_TENS_EN = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

# fmt: off
_HI_0_99 = [
    "शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ",
    "दस", "ग्यारह", "बारह", "तेरह", "चौदह", "पंद्रह", "सोलह", "सत्रह", "अठारह", "उन्नीस",
    "बीस", "इक्कीस", "बाईस", "तेईस", "चौबीस", "पच्चीस", "छब्बीस", "सत्ताईस", "अट्ठाईस", "उनतीस",
    "तीस", "इकतीस", "बत्तीस", "तैंतीस", "चौंतीस", "पैंतीस", "छत्तीस", "सैंतीस", "अड़तीस", "उनतालीस",
    "चालीस", "इकतालीस", "बयालीस", "तैंतालीस", "चवालीस", "पैंतालीस", "छियालीस", "सैंतालीस", "अड़तालीस", "उनचास",
    "पचास", "इक्यावन", "बावन", "तिरपन", "चौवन", "पचपन", "छप्पन", "सत्तावन", "अट्ठावन", "उनसठ",
    "साठ", "इकसठ", "बासठ", "तिरसठ", "चौंसठ", "पैंसठ", "छियासठ", "सड़सठ", "अड़सठ", "उनहत्तर",
    "सत्तर", "इकहत्तर", "बहत्तर", "तिहत्तर", "चौहत्तर", "पचहत्तर", "छिहत्तर", "सतहत्तर", "अठहत्तर", "उन्यासी",
    "अस्सी", "इक्यासी", "बयासी", "तिरासी", "चौरासी", "पचासी", "छियासी", "सत्तासी", "अट्ठासी", "नवासी",
    "नब्बे", "इक्यानवे", "बानवे", "तिरानवे", "चौरानवे", "पचानवे", "छियानवे", "सत्तानवे", "अट्ठानवे", "निन्यानवे",
]
# fmt: on
assert len(_HI_0_99) == 100

_ORDINAL_EN = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh",
    8: "eighth", 9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth", 13: "thirteenth",
    14: "fourteenth", 15: "fifteenth", 16: "sixteenth", 17: "seventeenth", 18: "eighteenth",
    19: "nineteenth", 20: "twentieth", 30: "thirtieth",
}

# (value, English word, Hindi word), largest first. Crore can exceed 99 and recurses.
_SCALES = [
    (10_000_000, "crore", "करोड़"),
    (100_000, "lakh", "लाख"),
    (1_000, "thousand", "हज़ार"),
    (100, "hundred", "सौ"),
]


def _below_100_en(n: int) -> str:
    if n < 20:
        return _ONES_EN[n]
    tens, ones = divmod(n, 10)
    return _TENS_EN[tens] + (f"-{_ONES_EN[ones]}" if ones else "")


def number_en(n: int) -> str:
    """12500 -> 'twelve thousand five hundred'; 125000 -> 'one lakh twenty-five thousand'."""
    if n < 0:
        return "minus " + number_en(-n)
    if n < 100:
        return _below_100_en(n)
    parts = []
    for value, word, _ in _SCALES:
        if n >= value:
            count, n = divmod(n, value)
            parts.append(f"{number_en(count)} {word}")
    if n:
        parts.append(_below_100_en(n))
    return " ".join(parts)


def number_hi(n: int) -> str:
    """12500 -> 'बारह हज़ार पाँच सौ'; 125000 -> 'एक लाख पच्चीस हज़ार'."""
    if n < 0:
        return "माइनस " + number_hi(-n)
    if n < 100:
        return _HI_0_99[n]
    parts = []
    for value, _, word in _SCALES:
        if n >= value:
            count, n = divmod(n, value)
            parts.append(f"{number_hi(count)} {word}")
    if n:
        parts.append(_HI_0_99[n])
    return " ".join(parts)


def number_words(n: int, lang: Language) -> str:
    """Numbers in Hinglish are said in English, as Indian call agents do for amounts."""
    return number_hi(n) if lang == "hi" else number_en(n)


def rupees(n: int, lang: Language) -> str:
    """12500 -> 'twelve thousand five hundred rupees' / 'बारह हज़ार पाँच सौ रुपये'."""
    if lang == "hi":
        return f"{number_hi(n)} {'रुपया' if n == 1 else 'रुपये'}"
    return f"{number_en(n)} {'rupee' if n == 1 else 'rupees'}"


def ordinal_en(n: int) -> str:
    """5 -> 'fifth', 21 -> 'twenty-first', 30 -> 'thirtieth'."""
    if n in _ORDINAL_EN:
        return _ORDINAL_EN[n]
    tens, ones = divmod(n, 10)
    if n < 100 and ones:
        return f"{_TENS_EN[tens]}-{_ORDINAL_EN[ones]}"
    raise ValueError(f"ordinal_en supports 1-99, got {n}")


def count_words(n: int, unit_en: str, unit_hi: str, lang: Language) -> str:
    """count_words(12, 'day', 'दिन', 'en') -> 'twelve days'. Hindi units do not inflect here."""
    if lang == "hi":
        return f"{number_hi(n)} {unit_hi}"
    return f"{number_en(n)} {unit_en if n == 1 else unit_en + 's'}"


def digits(s: str, lang: Language) -> str:
    """Digit-by-digit read-back: '4217' -> 'four two one seven' / 'चार दो एक सात'."""
    table = _HI_0_99 if lang == "hi" else _ONES_EN
    return " ".join(table[int(ch)] for ch in s if ch.isdigit())


def year_words(y: int, lang: Language) -> str:
    """1988 -> 'nineteen eighty-eight' / 'उन्नीस सौ अट्ठासी'; 2005 -> 'two thousand five'."""
    if lang == "hi":
        if 1100 <= y <= 1999:
            hundreds, rest = divmod(y, 100)
            return f"{_HI_0_99[hundreds]} सौ" + (f" {_HI_0_99[rest]}" if rest else "")
        return number_hi(y)
    if 2000 <= y <= 2009:
        return number_en(y)
    if 1100 <= y <= 2099:
        hi, lo = divmod(y, 100)
        if lo == 0:
            return f"{_below_100_en(hi)} hundred"
        if lo < 10:
            return f"{_below_100_en(hi)} oh {_ONES_EN[lo]}"
        return f"{_below_100_en(hi)} {_below_100_en(lo)}"
    return number_en(y)


# --- reading numbers the caller said ----------------------------------------------------

_HI_WORD_TO_N = {w: n for n, w in enumerate(_HI_0_99) if w}
# Common spoken variants (STT spellings differ from the table's).
_HI_WORD_TO_N.update({"बानबे": 92, "बयानवे": 92, "बानवें": 92, "निन्नानवे": 99, "निनानवे": 99, "अठासी": 88, "पचासी": 85,
                      "उनासी": 79, "उन्नासी": 79, "उनयासी": 79, "उन्यासि": 79, "नवासि": 89, "सतासी": 87,
                      "उनहत्तर": 69, "उन्हत्तर": 69, "उनसत्तर": 69})
# Devanagari letters only: "।" (U+0964) and "॥" are in the block but end a sentence.
_HI_LETTERS = r"[\u0900-\u0963\u0966-\u097F]+"
_HI_YEAR = re.compile(rf"(उन्नीस|बीस)\s*सौ\s+({_HI_LETTERS})|दो\s*ह(?:ज़|ज़|ज)ार\s+({_HI_LETTERS})")


def spoken_year_hi(text: str) -> int | None:
    """'उन्नीस सौ बानवे' -> 1992, 'दो हज़ार पाँच' -> 2005; None if no Hindi year is said.

    Read in code because the LLM misheard बानवे (92) as निन्यानवे (99) on a live call."""
    m = _HI_YEAR.search(text or "")
    if not m:
        return None
    if m.group(3):
        n = _HI_WORD_TO_N.get(m.group(3))
        return 2000 + n if n is not None else None
    n = _HI_WORD_TO_N.get(m.group(2))
    if n is None:
        return None
    return (1900 if m.group(1) == "उन्नीस" else 2000) + n


_DATE_HINT = re.compile(
    r"\d|january|february|march|april|may|june|july|august|september|october|november|december|"
    r"\b(?:nineteen|twenty|thirty|first|second|third|fourth|fifth|tenth|eleventh|twelfth|teen)|"
    r"जनवरी|फ़रवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर|सौ|हज़ार",
    re.IGNORECASE,
)


def sounds_like_a_date_or_number(text: str) -> bool:
    """Does the caller's line contain a date or digits at all (so a verification answer is
    possible)? Lets an answer volunteered before the question count, without letting the model
    verify on a bare "yes"."""
    return bool(_DATE_HINT.search(text or ""))


_TIME_HINT = re.compile(
    r"\d|\b(?:today|tonight|tomorrow|day after|morning|afternoon|evening|night|noon|later|after|before|"
    r"o'?clock|a\.?m\b|p\.?m\b|hour|minute|week|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|quarter|"
    r"kal|parso|aaj|shaam|sham|subah|dopahar|raat|baje|baad|ghante)\b|"
    r"कल|परसों|आज|शाम|सुबह|दोपहर|रात|बजे|बाद|घंटे|हफ़्ते|हफ्ते|सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार",
    re.IGNORECASE,
)


def mentions_a_time(text: str) -> bool:
    """Did the caller say anything about when (a time, day or "later")? A callback time the
    caller never gave must not be booked (eval S17: the model invented "tomorrow at ten")."""
    return bool(_TIME_HINT.search(text or ""))


# Relative days a caller says instead of a date. Hindi has words for up to three days ahead:
# कल (+1), परसों (+2), तरसों/नरसों (+3). "N din baad" / "N दिन बाद" / "in N days" too.
_REL_WORDS = [
    (3, r"tarso|tarson|narso|narson|तरसों|तरसो|नरसों|नरसो"),
    (2, r"parso|parson|परसों|परसो|day after tomorrow"),
    (1, r"kal|कल|tomorrow"),
    (0, r"aaj|आज|today"),
]
_SMALL_NUMS = {
    "ek": 1, "एक": 1, "one": 1, "do": 2, "दो": 2, "two": 2, "teen": 3, "तीन": 3, "three": 3,
    "char": 4, "chaar": 4, "चार": 4, "four": 4, "paanch": 5, "panch": 5, "पाँच": 5, "पांच": 5, "five": 5,
    "chhe": 6, "che": 6, "छह": 6, "छः": 6, "six": 6, "saat": 7, "सात": 7, "seven": 7,
    "aath": 8, "आठ": 8, "eight": 8, "nau": 9, "नौ": 9, "nine": 9, "das": 10, "दस": 10, "ten": 10,
}
_N_DAYS = re.compile(
    r"(?:in\s+)?(\d{1,2}|" + "|".join(sorted(_SMALL_NUMS, key=len, reverse=True)) + r")\s*"
    r"(?:din|दिन|days?)\s*(?:baad|bad|बाद|later|mein|में)?",
    re.IGNORECASE,
)


def relative_day_offset(text: str) -> int | None:
    """Days ahead the caller meant by 'parso', 'तरसों', 'do din baad', 'in 3 days'; None if
    they named no relative day. Code resolves these so the model's calendar arithmetic (or a
    kal/parso mix-up) can't record the wrong promise date."""
    t = text or ""
    m = _N_DAYS.search(t)
    if m:
        n = m[1].lower()
        return int(n) if n.isdigit() else _SMALL_NUMS.get(n)
    for offset, words in _REL_WORDS:
        if re.search(rf"(?<![\w\u0900-\u0963\u0966-\u097F])(?:{words})(?![\w\u0900-\u0963\u0966-\u097F])", t, re.IGNORECASE):
            return offset
    return None
