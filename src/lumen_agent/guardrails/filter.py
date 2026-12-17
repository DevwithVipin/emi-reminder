"""The output guardrail as a pure function over one sentence of agent speech.

Three checks, in this order:
1. Threats, pressure, shaming: the sentence is dropped. Always on.
2. Promises (waiver, discount, restructuring, fee reversal): replaced with a safe line that
   offers the human team, unless the same clause clearly declines ("I can't waive it").
3. Disclosure before verification: any money, number or loan word is replaced with a safe
   line. Phrases the code itself asked the agent to say (a read-back of what the caller
   said) are exempt.

Digits and symbols are spelled out first, so "₹12,500" is checked as "twelve thousand five
hundred rupees" and can never slip past as a bare number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from lumen_agent.guardrails.patterns import (
    DISCLOSURE_RE,
    NEGATION_RE,
    PROMISE_RE,
    THREAT_RE,
    normalize,
)
from lumen_agent.language import Language
from lumen_agent.persona import Gendered
from lumen_agent.speech.normalize import spell_out

BlockKind = Literal["threat", "promise", "disclosure"]

SAFE_LINES: dict[str, dict[str, str]] = {
    "disclosure": Gendered({
        "en": "I can share the details once I've confirmed I'm speaking with the right person.",
        "hi": "सही व्यक्ति से बात की पुष्टि होने के बाद ही मैं जानकारी दे {सकती|सकता} हूँ।",
        "hinglish": "Details मैं तभी share कर {सकती|सकता} हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर {रही|रहा} हूँ।",
    }),
    "promise": Gendered({
        "en": "I'm not able to change the amount or charges myself, but I can ask our team to call you about it.",
        "hi": "राशि या चार्ज में बदलाव मैं ख़ुद नहीं कर {सकती|सकता}, लेकिन हमारी टीम से आपको कॉल करवा {सकती|सकता} हूँ।",
        "hinglish": "Amount या charges में बदलाव मैं ख़ुद नहीं कर {सकती|सकता}, लेकिन हमारी team से आपको call करवा {सकती|सकता} हूँ।",
    }),
    # Anything the agent has no information or action for: a callback from the team, never a
    # made-up "let me check the system".
    "no_info": Gendered({
        "en": "I don't have that information on this call, but I can have our team call you back about it. Would that be okay?",
        "hi": "इसकी जानकारी अभी मेरे पास नहीं है, लेकिन मैं हमारी टीम से आपको इस बारे में कॉल करवा {सकती|सकता} हूँ। क्या यह ठीक रहेगा?",
        "hinglish": "इसकी information अभी मेरे पास नहीं है, लेकिन मैं हमारी team से आपको इस बारे में call करवा {सकती|सकता} हूँ। ठीक रहेगा?",
    }),
    "empty": Gendered({
        "en": "I understand.",
        "hi": "मैं समझ {रही|रहा} हूँ।",
        "hinglish": "मैं समझ {रही|रहा} हूँ।",
    }),
}

_CLAUSE_SPLIT = re.compile(r"[,;:—–]|\b(?:but|and|so|though)\b|लेकिन|पर|और|lekin|par\b", re.IGNORECASE)


@dataclass
class Block:
    kind: BlockKind
    term: str
    sentence: str


@dataclass
class FilterResult:
    text: str
    blocks: list[Block] = field(default_factory=list)


def _promise_hit(sentence: str) -> str | None:
    for clause in _CLAUSE_SPLIT.split(sentence):
        m = PROMISE_RE.search(clause)
        if m and not NEGATION_RE.search(clause[: m.start()]):
            return m.group(0)
    return None


def _strip_allowed(text: str, allow: list[str]) -> str:
    for phrase in allow:
        if phrase:
            text = text.replace(normalize(phrase), " ")
    return text


def filter_sentence(
    sentence: str,
    *,
    verified: bool,
    lang: Language,
    allow: list[str] | None = None,
    today: date | None = None,
) -> FilterResult:
    text = spell_out(normalize(sentence), lang, today)
    if not text.strip():
        return FilterResult("")

    m = THREAT_RE.search(text)
    if m:
        return FilterResult("", [Block("threat", m.group(0), text)])

    term = _promise_hit(text)
    if term:
        return FilterResult(SAFE_LINES["promise"][lang], [Block("promise", term, text)])

    if not verified:
        m = DISCLOSURE_RE.search(_strip_allowed(text, allow or []))
        if m:
            return FilterResult(SAFE_LINES["disclosure"][lang], [Block("disclosure", m.group(0), text)])

    return FilterResult(text)
