"""Speech-recognition style errors applied to the simulated borrower's text before the agent sees it.

Text-level evals otherwise hand the agent perfect transcripts. This layer imitates common STT
mistakes so recovery is tested: dropped short words, teen/ty confusions ("fourteen" ->
"forty"), one wrong digit in a spoken number, and inserted fillers. It is seeded, so a run can
be replayed exactly. A digit string is corrupted at most once per call: a real mishearing the
read-back should recover from, not an impossible verification.
"""

from __future__ import annotations

import random
import re

TEEN_TY = {
    "thirteen": "thirty", "fourteen": "forty", "fifteen": "fifty", "sixteen": "sixty",
    "seventeen": "seventy", "eighteen": "eighty", "nineteen": "ninety",
}
TEEN_TY.update({v: k for k, v in list(TEEN_TY.items())})
HOMOPHONES = {"two": "to", "four": "for", "eight": "ate", "pay": "pe", "link": "lynk", "send": "sent"}
FILLERS_EN = ["uh", "um", "hmm"]
FILLERS_HI = ["अं", "हम्म"]
DIGIT_NEIGHBOUR = {"0": "8", "1": "7", "2": "3", "3": "2", "4": "9", "5": "9", "6": "5", "7": "1", "8": "0", "9": "4"}
_WORD = re.compile(r"\S+")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


class AsrNoise:
    def __init__(self, rate: float, seed: int):
        self.rate = max(0.0, min(rate, 0.5))
        self.rng = random.Random(seed)
        self.digits_corrupted = False
        self.changes: list[tuple[str, str]] = []  # (original, heard) per changed turn

    def apply(self, text: str) -> str:
        if self.rate <= 0 or not text.strip():
            return text
        out: list[str] = []
        for token in _WORD.findall(text):
            out.extend(self._token(token))
        if self.rng.random() < self.rate:
            hindi = bool(_DEVANAGARI.search(text))
            out.insert(0, self.rng.choice(FILLERS_HI if hindi else FILLERS_EN))
        heard = " ".join(out)
        if heard != text:
            self.changes.append((text, heard))
        return heard

    def _token(self, token: str) -> list[str]:
        core = token.strip(".,!?;:\"'।")
        lower = core.lower()
        if not core or self.rng.random() >= self.rate:
            return [token]
        if core.isdigit() and len(core) >= 2:
            if self.digits_corrupted:
                return [token]
            self.digits_corrupted = True
            i = self.rng.randrange(len(core))
            wrong = core[:i] + DIGIT_NEIGHBOUR[core[i]] + core[i + 1:]
            return [token.replace(core, wrong, 1)]
        if lower in TEEN_TY:
            return [token.replace(core, TEEN_TY[lower], 1)]
        if lower in HOMOPHONES:
            return [token.replace(core, HOMOPHONES[lower], 1)]
        if len(core) <= 3 and not core.isdigit():
            return []  # short words are the ones STT drops
        return [token]
