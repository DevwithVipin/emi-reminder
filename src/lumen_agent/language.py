"""Conversation languages.

- ``en``: English.
- ``hi``: Hindi, written in Devanagari for TTS.
- ``hinglish``: Hindi/English code-mixing as Indian call agents speak it. Hindi words are
  written in Devanagari and English words (EMI, payment link, amounts) in Latin script, which
  is the form multilingual TTS voices read most naturally.
"""

import re
from typing import Literal, get_args

Language = Literal["en", "hi", "hinglish"]
LANGUAGES: tuple[str, ...] = get_args(Language)


def tts_language(lang: Language) -> str:
    """Language code the TTS should be set to. Hinglish is spoken by the Hindi voice."""
    return "en" if lang == "en" else "hi"


_WORDS = re.compile(r"[A-Za-zऀ-ॣ०-ॿ]+")


def written_language(text: str) -> Language | None:
    """The language a line of agent text is written in, by the share of Devanagari words:
    'hi' (mostly Devanagari; loanwords like EMI allowed), 'hinglish' (a real mix) or 'en'.
    None for lines too short to tell ("OK.", "Arjun जी।")."""
    words = _WORDS.findall(text)
    if len(words) < 3:
        return None
    ratio = sum(any("ऀ" <= c <= "ॿ" for c in w) for w in words) / len(words)
    if ratio >= 0.6:
        return "hi"
    if ratio >= 0.15:
        return "hinglish"
    return "en"


# Words that don't show which language the caller is speaking: acknowledgements, greetings,
# and loanwords every Hindi speaker uses.
_NEUTRAL = {
    "ok", "okay", "k", "hello", "hi", "hey", "yes", "yeah", "no", "haan", "han", "ji", "hmm", "hm",
    "sorry", "thanks", "thank", "you", "bye", "please", "emi", "upi", "acha", "accha", "achha",
    # The same acknowledgements in Devanagari ("हां हां", "ठीक है ठीक है" show no language).
    "हां", "हाँ", "जी", "अच्छा", "ओके", "हेलो", "हम्म", "ठीक", "है", "बाय", "थैंक", "यू", "सॉरी",
    # A date of birth or amount said in English words inside a Hindi call is the norm, not a
    # language switch (G13 run: "तीस january nineteen seventy nine" flipped the call).
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand",
    "lakh", "first", "second", "third", "fourth", "fifth", "th", "st", "nd", "rd",
}


# Hindi written in Latin script by the speech recogniser ("salary aane ke baad kar dunga").
# Ambiguous words ("to", "me", "do", "main") are left out.
_ROMAN_HINDI = {
    "hai", "hain", "nahi", "nahin", "nai", "kya", "kar", "karo", "karna", "karunga", "karungi", "dunga",
    "dungi", "denge", "ke", "ki", "ka", "ko", "se", "mein", "hum", "aap", "aapka", "aapko", "mera", "meri",
    "mujhe", "tum", "ho", "hoon", "hu", "tha", "thi", "abhi", "baad", "pehle", "kal", "parso", "aaj", "wala",
    "wali", "kyun", "kaise", "kab", "kitna", "kitne", "paisa", "paise", "theek", "thik", "sab", "bhi",
    "lekin", "aur", "aane", "jayega", "hoga", "raha", "rahi", "sakta", "sakti", "chahiye", "matlab", "yaar",
    "bol", "baat", "bataya", "bata", "dijiye", "kijiye", "tarikh", "tareekh", "aati", "aata", "maine", "mere",
    "paas", "thoda", "thodi", "zaroor", "bilkul", "sahi", "galat", "dekhiye", "abhi", "naam", "ji",
    "ek", "teen", "char", "paanch", "saat", "aath", "nau", "das", "bees", "tees", "unnees", "sau", "hazaar",
}


def caller_message_language(text: str) -> Language | None:
    """What one caller message is in: 'en', 'hi', 'hinglish' (a real mix), or None when it
    can't tell (too short, only acknowledgements, dates or numbers)."""
    words = [w for w in _WORDS.findall(text or "") if w.lower() not in _NEUTRAL]
    if len(words) < 2:
        return None
    hindi = sum(1 for w in words if not w.isascii() or w.lower() in _ROMAN_HINDI)
    share = hindi / len(words)
    if share >= 0.8:
        return "hi"
    if share <= 0.2:
        return "en"
    return "hinglish"


def language_from_last_two(recent: list[Language]) -> Language | None:
    """The call's language from the caller's last two messages that showed one: both English
    -> en, both Hindi -> hi, anything else (a mix, or one of each) -> hinglish. None until
    there are two. Two in a row, so one garbled line can't flip the call."""
    if len(recent) < 2:
        return None
    a, b = recent[-2:]
    if a == b == "en":
        return "en"
    if a == b == "hi":
        return "hi"
    return "hinglish"


# Formal or literary Hindi no phone agent says, and what they say instead. Applied to the
# agent's Hindi/Hinglish speech before TTS (the prompt asks for plain words; this is the net).
_EVERYDAY = [
    ("भुगतान लिंक", "payment link"), ("भुगतान", "payment"), ("सुविधाजनक", "ठीक"),
    ("विशेषज्ञ", "officer"), ("अनुमानित", "लगभग"), ("सटीक राशि", "exact amount"), ("सटीक", "exact"),
    ("राशि", "amount"), ("जन्म तिथि", "date of birth"), ("जन्मतिथि", "date of birth"),
    ("सुरक्षा जाँच", "security check"), ("सुरक्षा जांच", "security check"), ("उपलब्ध", "available"),
    ("योजना", "plan"), ("पंजीकृत", "registered"), ("विस्तार से", "detail में"),
    ("वित्तीय कठिनाई", "financial problem"), ("वित्तीय", "financial"), ("कठिनाई", "problem"),
    ("तनावपूर्ण", "tension वाला"), ("सदस्य", "member"), ("संपर्क", "contact"), ("स्थिति", "situation"),
]
_EVERYDAY_RE = [(re.compile(rf"(?<![\u0900-\u0963\u0966-\u097F]){re.escape(a)}(?![\u0900-\u0963\u0966-\u097F])"), b)
                for a, b in _EVERYDAY]


def everyday_words(text: str) -> str:
    for rx, b in _EVERYDAY_RE:
        text = rx.sub(b, text)
    return text
