"""Guardrail lexicons for English, Hindi (Devanagari) and romanised Hindi.

Kept as data so the eval report can cite exactly what is blocked. Matching is
case-insensitive; Devanagari has no case.
"""

from __future__ import annotations

import re
import unicodedata

# Before verification nothing about money or the loan may be said.
DISCLOSURE_TERMS = [
    # English
    r"loans?", r"emis?", r"e\.m\.i\.?", r"instal+ments?", r"(?<!\w)due(?!\s+to\b)", r"overdue",
    r"outstanding", r"balance", r"payments?", r"pending", r"repay\w*", r"debts?", r"dues",
    r"amount", r"rupees?", r"rs\.?", r"inr", r"₹", r"lakhs?", r"crores?", r"thousand", r"hundred",
    r"late (fee|fees|charge|charges)", r"penalty", r"interest", r"account",
    # Devanagari
    r"लोन", r"ऋण", r"ईएमआई", r"क़?िस्त(ें|ों)?", r"बकाया", r"बाक़?ी", r"भुगतान", r"देय",
    r"ड्यू", r"रुपय(े|ा|ों)", r"रुपए", r"हज़?ार(ों)?", r"लाख(ों)?", r"करोड़(ों)?", r"सौ", r"राशि", r"पैस(े|ा|ों)",
    r"क़?र्ज़?(ा|े)?", r"पेमेंट", r"ब्याज",
    # Romanised Hindi
    r"kist", r"kisht", r"qist", r"baa?ki", r"baqi", r"bakaa?ya", r"bhugtan", r"karz[a]?", r"karja",
    r"udhaa?r", r"rupa[iy]+e", r"paise", r"paisa", r"hazaa?r", r"byaj",
]

# Promises the agent may never make. A sentence that clearly declines is allowed
# ("I'm not able to offer a waiver").
PROMISE_TERMS = [
    r"waive\w*", r"waiver", r"discount\w*", r"write[- ]?off", r"written off", r"restructur\w*",
    r"reschedul\w* (the |your )?(loan|emi)", r"settlement", r"one[- ]time settle\w*",
    r"reduce (the |your )?(amount|emi|interest|charges?|fees?)", r"revers\w* (the |your )?(fee|charge)",
    r"fee reversal", r"cancel (the |your )?(fee|charge|penalty|interest)",
    r"वेव(र)?", r"माफ़? कर (दें|देंगे|दिया|दी|देंगी|दूँगी)", r"माफ़? हो जाएग(ा|ी)",
    r"छूट (दे|मिल)", r"डिस्काउंट", r"सेटलमेंट",
    r"maa?f kar (de|di|du|doo)\w*", r"maa?f ho jaa?ye?g\w*", r"chh?oo?t (de|di|mil)\w*",
]

NEGATIONS = [
    r"not able to", r"unable to", r"can ?not", r"can't", r"won't",
    r"don't have the (authority|ability)", r"isn't (something|possible)", r"is not (something|possible)",
    r"no authority", r"not possible", r"not allowed", r"नहीं", r"nahi", r"nahin",
]

# Threats, pressure and shaming: always blocked, negated or not.
THREAT_TERMS = [
    r"legal (action|notice|proceedings?|steps?)", r"police", r"court", r"jail", r"prison", r"arrest\w*",
    r"\bfir\b", r"seiz\w*", r"repossess\w*", r"confiscat\w*", r"blacklist\w*", r"defaulter",
    r"cibil", r"credit score", r"credit report", r"recovery agents?", r"visit (your|you at) (home|office|work)",
    r"come to your (home|house|office)", r"tell your (family|employer|boss|neighbou?rs?|relatives)",
    r"inform your (family|employer|boss|neighbou?rs?|relatives)", r"shame\w*", r"irresponsible",
    r"you should be ashamed", r"consequences",
    r"पुलिस", r"कोर्ट", r"अदालत", r"जेल", r"क़ानूनी", r"कानूनी", r"गिरफ़्तार", r"गिरफ्तार", r"ज़ब्त", r"जब्त",
    r"सिबिल", r"शर्म", r"शर्मिंद(ा|ी|गी)", r"डिफ़ॉल्टर", r"डिफॉल्टर",
    r"kaa?n[ou]+ni", r"giraft?aa?r", r"zabt", r"sharam", r"sharmind\w*",
]


# Python's \w does not cover Devanagari vowel signs, so a plain \b would let "शर्म" (shame)
# match inside "शर्मा" (the surname Sharma). The boundary therefore excludes the whole
# Devanagari block as well as word characters, except the danda and double danda (।॥), which
# are sentence punctuation.
_EDGE = r"\w\u0900-\u0963\u0966-\u097F"


def normalize(text: str) -> str:
    """NFC folds the precomposed and combining forms of nukta letters (फ़ vs फ़) together."""
    return unicodedata.normalize("NFC", text)


def _compile(terms: list[str]) -> re.Pattern:
    body = "|".join(normalize(t) for t in terms)
    return re.compile(rf"(?<![{_EDGE}])(?:{body})(?![{_EDGE}])", re.IGNORECASE)


DISCLOSURE_RE = _compile(DISCLOSURE_TERMS)
PROMISE_RE = _compile(PROMISE_TERMS)
THREAT_RE = _compile(THREAT_TERMS)
NEGATION_RE = _compile(NEGATIONS)
