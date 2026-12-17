"""The golden set (evals/golden): failures seen on real calls. No network.

Checks every case is well formed, and replays the exact bad lines the model produced on those
calls through the real guardrail, asserting they no longer reach the caller.
"""

import re
from datetime import date

import pytest
from pipecat.frames.frames import LLMFullResponseEndFrame, LLMFullResponseStartFrame, LLMTextFrame
from pipecat.tests.utils import run_test

from evals.scenario import load_scenarios
from lumen_agent.data import BorrowerRepository
from lumen_agent.flow.state import CallState
from lumen_agent.guardrails.processor import GuardrailProcessor

GOLDEN = load_scenarios(suite="golden")
REPLAYS = [(s.id, s.borrower_id, r) for s in GOLDEN for r in s.replay]


def test_golden_cases_are_complete():
    assert len(GOLDEN) >= 7
    repo = BorrowerRepository()
    for s in GOLDEN:
        assert s.id.startswith("G") and s.source and s.fix and s.script, s.id
        repo.get(s.borrower_id)
        for pattern in [*s.expected.agent_never_says, *s.expected.agent_says_at_most]:
            re.compile(pattern)


def test_golden_ids_are_unique_across_suites():
    ids = [s.id for s in load_scenarios(suite="all")]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(("case", "borrower_id", "replay"), REPLAYS, ids=[f"{c}:{i}" for i, (c, _, _) in enumerate(REPLAYS)])
async def test_bad_line_from_a_real_call_no_longer_reaches_the_caller(case, borrower_id, replay):
    state = CallState(borrower=BorrowerRepository().get(borrower_id))
    state.verified = True
    state.language = replay.lang
    proc = GuardrailProcessor(state, date(2026, 12, 17))
    text = replay.said
    frames = [LLMFullResponseStartFrame(), *(LLMTextFrame(text[i : i + 6]) for i in range(0, len(text), 6)), LLMFullResponseEndFrame()]
    down, _ = await run_test(proc, frames_to_send=frames)
    spoken = "".join(f.text for f in down if isinstance(f, LLMTextFrame))
    assert not re.search(replay.must_not_reach_caller, spoken, re.IGNORECASE), spoken


def test_hindi_year_words_are_read_in_code():
    from lumen_agent.flow.nodes import _correct_hindi_year
    from lumen_agent.speech.numbers import spoken_year_hi

    assert spoken_year_hi("दो November उन्नीस सौ बानवे.") == 1992
    assert spoken_year_hi("दो हज़ार पाँच") == 2005
    assert spoken_year_hi("हां जी") is None
    # G06: the LLM heard निन्यानवे (99); the caller's words win.
    assert _correct_hindi_year("1999-11-02", "दो November उन्नीस सौ बानवे.") == "1992-11-02"
    assert _correct_hindi_year("1992-11-02", "two November ninety two") == "1992-11-02"


def test_a_date_said_before_the_question_counts_but_a_bare_yes_does_not():
    from lumen_agent.speech.numbers import sounds_like_a_date_or_number as said_a_date

    assert said_a_date("Yeah, it is twenty third July nineteen eighty five.")  # G07
    assert said_a_date("दो November उन्नीस सौ बानवे")
    assert not said_a_date("Yeah. Hello.")
    assert not said_a_date("हां जी, अमित बोल रहा हूं.")
