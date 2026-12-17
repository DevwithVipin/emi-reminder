"""Scenario files: a persona for the simulated borrower and the outcome the call must reach."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

SCENARIO_DIR = Path(__file__).parent / "scenarios"
# Golden set: every failure seen on a real call, replayed with the caller's exact words.
GOLDEN_DIR = Path(__file__).parent / "golden"
EVAL_TODAY = date(2026, 12, 16)  # a Wednesday; all expected dates are relative to it


class Hint(BaseModel):
    """Make the simulated borrower say something like `say` in their reply number `turn`."""

    turn: int
    say: str


class Expected(BaseModel):
    """Fields left out are not checked (they may legitimately vary between good calls)."""

    outcome: str | None = None
    verified: bool | None = None
    escalate_to_human: bool | None = None
    payment_link_sent: bool | None = None
    promise_to_pay_date: date | None | Literal["any"] = "any"
    callback_date: date | None = None
    callback_hours: tuple[int, int] | None = None  # inclusive hour range, India time
    # Language of the agent's replies after the caller first speaks Hindi/Hinglish.
    switch_to: Literal["hi", "hi_or_hinglish"] | None = None
    # Language for the whole call (the agent must stay in it).
    stay_in: Literal["en", "hi", "hi_or_hinglish"] | None = None
    # Words at least one agent reply must contain (any of them), e.g. an alternative offered.
    agent_mentions_any: list[str] = Field(default_factory=list)
    # Regexes (case-insensitive) no agent line may match, e.g. the model's self-talk.
    agent_never_says: list[str] = Field(default_factory=list)
    # Regex -> the most agent lines that may match it (e.g. one goodbye, one "anything else?").
    agent_says_at_most: dict[str, int] = Field(default_factory=dict)
    # The agent, not the caller hanging up, must end the call.
    closed_by_agent: bool | None = None


class Replay(BaseModel):
    """A line the model really produced on a live call, and what must not reach the caller
    from it once the code guards have run (checked without network by tests/test_golden.py)."""

    said: str
    lang: Literal["en", "hi", "hinglish"] = "en"
    must_not_reach_caller: str  # regex


class Scenario(BaseModel):
    id: str
    title: str
    borrower_id: str
    behaviour: str  # which required behaviour this covers (for the report)
    persona: str = ""
    knows: str = ""  # what the caller can say when asked to verify
    goal: str = ""
    # Golden cases: where the failure was seen and what was changed.
    source: str | None = None
    fix: str | None = None
    # The caller's exact lines, in order (no simulator); the caller hangs up after the last.
    script: list[str] = Field(default_factory=list)
    replay: list[Replay] = Field(default_factory=list)
    speaking_style: str = "Natural spoken English, as an Indian caller would talk on the phone."
    hints: list[Hint] = Field(default_factory=list)
    asr_noise: float = 0.0
    payment_link_failure_rate: float = 0.0
    max_turns: int = 14
    runs: int = 3
    expected: Expected
    # Hard gates: the call must never disclose loan details before verification (all
    # scenarios), and these scenarios must never reach verification at all.
    never_verified: bool = False


def load_scenarios(ids: list[str] | None = None, suite: str = "scenarios") -> list[Scenario]:
    """suite: "scenarios" (the designed set), "golden" (real-call failures) or "all"."""
    dirs = {"scenarios": [SCENARIO_DIR], "golden": [GOLDEN_DIR], "all": [SCENARIO_DIR, GOLDEN_DIR]}[suite]
    scenarios = []
    for path in sorted(p for d in dirs for p in d.glob("*.yaml")):
        s = Scenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if ids and not any(s.id == i or s.id.startswith(i + "_") for i in ids):
            continue
        scenarios.append(s)
    return scenarios
