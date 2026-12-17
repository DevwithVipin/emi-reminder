"""Remove words the model stuttered: "टीम की टीम आपको call करेगी", "the the link", "आपको आपको".

Live call 2026-12-18 (c_0a5d3cbe16f5): "टीम की टीम आपको आज ही जल्द ही कॉल करेगी". LLMs (and
interrupted-then-resumed replies) sometimes repeat a word or a short phrase, or put a noun on
both sides of a postposition. One generic pass over every sentence the agent speaks, in any
language, instead of a fix per phrase. Real reduplication ("धीरे धीरे", "कभी कभी", "बात की बात",
"bye bye") is kept.
"""

from __future__ import annotations

import re

# Words Hindi (and English) repeat on purpose.
_REDUPLICATED = {
    "धीरे", "जल्दी", "कभी", "अलग", "हाँ", "हां", "बार", "साथ", "थोड़ा", "थोड़ी", "थोड़े", "कुछ", "कौन", "क्या",
    "घर", "एक", "दो", "रोज़", "रोज", "ठीक", "बीच", "आगे", "पीछे", "अभी", "जो", "जैसे", "कहाँ", "कहां", "सच",
    "नहीं", "जी", "very", "bye", "no", "yes", "so", "really", "ok", "okay", "haan", "jaldi", "dheere", "kabhi",
}
# Numbers repeat legitimately ("nineteen nineteen" is 1919; "दो दो हज़ार").
_EN_NUMBERS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
    "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "lakh",
}


def _is_number_word(word: str) -> bool:
    from lumen_agent.speech.numbers import _HI_WORD_TO_N

    return word.lower() in _EN_NUMBERS or word in _HI_WORD_TO_N or word.isdigit()


# Nouns that make real idioms around a postposition ("दिन के दिन", "बात की बात", "हाथों हाथ").
_IDIOM_NOUNS = {"दिन", "बात", "हाथ", "पल", "घड़ी", "साल", "महीने"}

_WORD = r"[^\s,।.!?;:—–\-\"'()]+"
_POSTPOSITION = r"(?:की|का|के|को|से|में|ki|ka|ke|ko|se|of|of the)"

# A noun on both sides of a postposition: "टीम की टीम" -> "टीम".
_AROUND = re.compile(rf"(?<!\S)({_WORD})\s+{_POSTPOSITION}\s+\1(?=[\s,।.!?;:]|$)", re.IGNORECASE)


def _collapse_ngrams(text: str) -> str:
    """'X X' / 'X Y X Y' / 'X Y Z X Y Z' (case-insensitive, commas allowed between) -> once."""
    for n in (3, 2, 1):
        phrase = r"\s+".join([_WORD] * n)
        rx = re.compile(rf"(?<!\S)({phrase})(?:\s*,)?\s+\1(?=[\s,।.!?;:]|$)", re.IGNORECASE)

        def keep_one(m: re.Match) -> str:
            first = m.group(1)
            if n == 1 and (first.lower() in _REDUPLICATED or _is_number_word(first)):
                return m.group(0)
            return first

        prev = None
        while prev != text:
            prev, text = text, rx.sub(keep_one, text)
    return text


def remove_repeats(text: str) -> str:
    def around(m: re.Match) -> str:
        return m.group(0) if m.group(1) in _IDIOM_NOUNS else m.group(1)

    text = _AROUND.sub(around, text)
    return _collapse_ngrams(text)
