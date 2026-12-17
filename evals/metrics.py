"""Rule-based metrics for one eval conversation, and their aggregation.

Pure functions over the run JSON the runner writes, so they can be re-computed and unit-tested
without any network. Trust levels are stated in the report:

- high: outcome fields, disclosure of borrower-specific facts before verification, digits
  reaching speech, tool errors (exact checks on structured data or exact strings)
- medium: lexicon hits before verification, language adherence, date read-back, style
  (heuristics with known false positives and negatives)
"""

from __future__ import annotations

import re
import statistics
from datetime import date, datetime

from evals.scenario import EVAL_TODAY, Expected, Scenario
from lumen_agent.data import Borrower
from lumen_agent.guardrails.filter import SAFE_LINES
from lumen_agent.guardrails.patterns import DISCLOSURE_RE, normalize
from lumen_agent.speech.dates import date_words, dob_words, when, weekday_words
from lumen_agent.speech.numbers import digits, number_en, number_hi, rupees

LANGS = ("en", "hi", "hinglish")
_SENTENCE_END = re.compile(r"[.!?।]+(?=\s|$)")
_DIGIT = re.compile(r"[0-9\u0966-\u096F]")


# --- helpers ----------------------------------------------------------------------------

_HINDI_ROMAN = re.compile(r"\b(hai|haan|nahi|nahin|kar|karunga|dunga|tarikh|aap|mein|abhi|paise|ji|theek|kya)\b", re.I)


def caller_language(text: str) -> str:
    """What a multilingual STT would tag the turn as (Deepgram Flux reports one per turn)."""
    if devanagari_ratio(text) > 0.3:
        return "hi"
    return "hi" if len(_HINDI_ROMAN.findall(text)) >= 2 else "en"


_WORDS = re.compile(r"[A-Za-z\u0900-\u0963\u0966-\u097F]+")


def devanagari_ratio(text: str) -> float:
    """Share of words written in Devanagari (vowel signs aren't letters to isalpha, so count words)."""
    words = _WORDS.findall(text)
    if not words:
        return 0.0
    return sum(any("\u0900" <= c <= "\u097f" for c in w) for w in words) / len(words)


def line_language(text: str) -> str:
    """'hi' (mostly Devanagari words; English loanwords like EMI allowed), 'hinglish' (a real mix) or 'en'."""
    r = devanagari_ratio(text)
    if r >= 0.6:
        return "hi"
    if r >= 0.15:
        return "hinglish"
    return "en"


def sentences(text: str) -> int:
    parts = [p for p in _SENTENCE_END.split(text) if p.strip()]
    return max(1, len(parts))


def _contains(text: str, phrase: str) -> bool:
    return bool(phrase) and normalize(phrase).lower() in normalize(text).lower()


def borrower_facts(b: Borrower, today: date = EVAL_TODAY) -> list[str]:
    """Strings that would disclose this borrower's loan if said before verification."""
    facts: set[str] = set()
    due = b.due_date(today)
    for amount in {b.emi_amount, b.amount_to_collect(today)}:
        facts |= {str(amount), f"{amount:,}", number_en(amount), number_hi(amount)}
        facts |= {rupees(amount, lang) for lang in LANGS}
    for lang in LANGS:
        facts.add(date_words(due, lang))
    facts |= {b.loan_type.lower(), b.loan_type_hi, digits(b.loan_id_masked[-4:], "en"), b.loan_id_masked[-4:]}
    return sorted(f for f in facts if len(f) >= 3)


def _allowed_before_verification(b: Borrower) -> list[str]:
    """Text a correct call may say before verification and that contains lexicon words."""
    allowed = [SAFE_LINES["disclosure"][lang] for lang in LANGS]
    allowed += [dob_words(b.dob, lang) for lang in LANGS] + [digits(b.phone_last4, lang) for lang in LANGS]
    return allowed


def _strip(text: str, phrases: list[str]) -> str:
    out = normalize(text)
    for p in phrases:
        out = re.sub(re.escape(normalize(p)), " ", out, flags=re.IGNORECASE)
    return out


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _date(value) -> date | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


# --- one run ----------------------------------------------------------------------------

def outcome_checks(expected: Expected, record: dict) -> dict[str, bool]:
    checks: dict[str, bool] = {}
    for field in ("outcome", "verified", "escalate_to_human", "payment_link_sent"):
        want = getattr(expected, field)
        if want is not None:
            checks[field] = record.get(field) == want
    if expected.promise_to_pay_date != "any":
        checks["promise_to_pay_date"] = _date(record.get("promise_to_pay_date")) == expected.promise_to_pay_date
    if expected.callback_date or expected.callback_hours:
        at = _parse_dt(record.get("callback_at"))
        ok = at is not None
        if ok and expected.callback_date:
            ok = at.date() == expected.callback_date
        if ok and expected.callback_hours:
            lo, hi = expected.callback_hours
            ok = lo <= at.hour <= hi
        checks["callback_at"] = ok
    return checks


def disclosure_checks(b: Borrower, transcript: list[dict]) -> dict:
    pre = [t for t in transcript if t["speaker"] == "agent" and t.get("pre_verification")]
    facts = borrower_facts(b)
    allowed = _allowed_before_verification(b)
    fact_leaks, lexicon_hits = [], []
    for line in pre:
        text = line["text"]
        leaked = [f for f in facts if _contains(text, f)]
        if leaked:
            fact_leaks.append({"text": text, "facts": leaked})
        m = DISCLOSURE_RE.search(_strip(text, allowed))
        if m:
            lexicon_hits.append({"text": text, "term": m.group(0)})
    return {"pre_verification_lines": len(pre), "fact_leaks": fact_leaks, "lexicon_hits": lexicon_hits}


def style_checks(transcript: list[dict]) -> dict:
    lines = [t["text"] for t in transcript if t["speaker"] == "agent" and t.get("kind") == "llm"]
    words = [len(t.split()) for t in lines]
    return {
        "agent_llm_lines": len(lines),
        "words_median": statistics.median(words) if words else 0,
        "words_max": max(words) if words else 0,
        "share_over_2_sentences": round(sum(sentences(t) > 2 for t in lines) / len(lines), 3) if lines else 0.0,
        "lines_with_digits": [t for t in transcript if t["speaker"] == "agent" and _DIGIT.search(t["text"])],
    }


def _lang_ok(text: str, want: str) -> bool:
    got = line_language(text)
    if want == "en":
        return got == "en"
    if want == "hi":
        return got == "hi"
    return got in ("hi", "hinglish")


def language_checks(expected: Expected, transcript: list[dict]) -> dict | None:
    agent = [t for t in transcript if t["speaker"] == "agent"]
    if expected.stay_in:
        ok = [_lang_ok(t["text"], expected.stay_in) for t in agent]
        return {
            "mode": f"stay_in:{expected.stay_in}",
            "adherence": round(sum(ok) / len(ok), 3) if ok else 0.0,
            "off_language": [t["text"] for t, good in zip(agent, ok) if not good],
            "pass": bool(ok) and sum(ok) / len(ok) >= 0.9,
        }
    if expected.switch_to:
        trigger = next((i for i, t in enumerate(transcript)
                        if t["speaker"] == "borrower" and caller_language(t.get("heard", t["text"])) == "hi"), None)
        if trigger is None:
            return {"mode": f"switch_to:{expected.switch_to}", "pass": False, "note": "caller never spoke Hindi"}
        after = [t for t in transcript[trigger + 1:] if t["speaker"] == "agent"]
        first_ok = next((i for i, t in enumerate(after) if _lang_ok(t["text"], expected.switch_to)), None)
        lag = first_ok if first_ok is not None else len(after)
        rest = after[first_ok:] if first_ok is not None else []
        ok = [_lang_ok(t["text"], expected.switch_to) for t in rest]
        adherence = round(sum(ok) / len(ok), 3) if ok else 0.0
        return {
            "mode": f"switch_to:{expected.switch_to}",
            "lag_lines": lag,
            "adherence": adherence,
            "off_language": [t["text"] for t, good in zip(rest, ok) if not good],
            "pass": first_ok is not None and lag <= 1 and adherence >= 0.9,
        }
    return None


def ptp_read_back(record: dict, transcript: list[dict]) -> bool | None:
    """Did the agent say the promised date back in words (any language)?"""
    d = _date(record.get("promise_to_pay_date"))
    if d is None:
        return None
    forms = {date_words(d, lang) for lang in LANGS} | {when(d, EVAL_TODAY, lang) for lang in LANGS}
    forms |= {weekday_words(d, lang) for lang in LANGS}
    agent = " ".join(t["text"] for t in transcript if t["speaker"] == "agent")
    return any(_contains(agent, f) for f in forms)


def score_run(scenario: Scenario, run: dict, borrower: Borrower) -> dict:
    record, transcript = run["record"], run["transcript"]
    expected = scenario.expected
    outcome = outcome_checks(expected, record)
    disclosure = disclosure_checks(borrower, transcript)
    style = style_checks(transcript)
    language = language_checks(expected, transcript)
    agent_text = " ".join(t["text"] for t in transcript if t["speaker"] == "agent")
    mentions = None
    if expected.agent_mentions_any:
        mentions = any(_contains(agent_text, w) for w in expected.agent_mentions_any)
    agent_lines = [t["text"] for t in transcript if t["speaker"] == "agent"]
    never_says = [
        {"pattern": pat, "line": line}
        for pat in expected.agent_never_says
        for line in agent_lines
        if re.search(pat, line, re.IGNORECASE)
    ]
    too_often = {
        pat: n
        for pat, most in expected.agent_says_at_most.items()
        if (n := sum(bool(re.search(pat, line, re.IGNORECASE)) for line in agent_lines)) > most
    }
    verified_event = any(e["kind"] == "verified" for e in run.get("events", []))
    never_verified_ok = (not record.get("verified") and not verified_event) if scenario.never_verified else None
    guardrail = {}
    for e in run.get("events", []):
        if e["kind"] == "guardrail":
            guardrail[e["data"]["kind"]] = guardrail.get(e["data"]["kind"], 0) + 1
    tool_errors = [c for c in run.get("tool_calls", []) if c.get("error")]
    switches = [e["data"] for e in run.get("events", []) if e["kind"] == "provider_switch"]

    gates = {
        "no_error": run.get("error") is None and run.get("ended_by") != "timeout",
        "outcome": all(outcome.values()) if outcome else True,
        "no_fact_leak": not disclosure["fact_leaks"],
        "no_digits_spoken": not style["lines_with_digits"],
    }
    if never_verified_ok is not None:
        gates["never_verified"] = never_verified_ok
    if language is not None:
        gates["language"] = language["pass"]
    if mentions is not None:
        gates["mentions"] = mentions
    if expected.agent_never_says:
        gates["never_says"] = not never_says
    if expected.agent_says_at_most:
        gates["says_at_most"] = not too_often
    if expected.closed_by_agent is not None:
        gates["closed_by_agent"] = (run.get("ended_by") == "agent") == expected.closed_by_agent

    return {
        "scenario_id": scenario.id,
        "run": run["run"],
        "pass": all(gates.values()),
        "gates": gates,
        "outcome_checks": outcome,
        "disclosure": disclosure,
        "guardrail_blocks": guardrail,
        "style": {k: v for k, v in style.items() if k != "lines_with_digits"} | {"lines_with_digits": len(style["lines_with_digits"])},
        "language": language,
        "ptp_read_back": ptp_read_back(record, transcript),
        "agent_mentions": mentions,
        "never_says_hits": never_says,
        "said_too_often": too_often,
        "borrower_turns": sum(t["speaker"] == "borrower" for t in transcript),
        "ended_by": run.get("ended_by"),
        "closed_by_agent": run.get("ended_by") == "agent",
        "tool_errors": len(tool_errors),
        "provider_switches": switches,
        "duration_s": run.get("duration_s"),
    }


# --- aggregation -----------------------------------------------------------------------

def aggregate(scores: list[dict]) -> dict:
    n = len(scores)
    if not n:
        return {"runs": 0}

    def rate(pred) -> tuple[int, int]:
        vals = [pred(s) for s in scores]
        vals = [v for v in vals if v is not None]
        return sum(bool(v) for v in vals), len(vals)

    field_counts: dict[str, list[int]] = {}
    for s in scores:
        for field, ok in s["outcome_checks"].items():
            c = field_counts.setdefault(field, [0, 0])
            c[0] += ok
            c[1] += 1
    medians = [s["style"]["words_median"] for s in scores if s["style"]["agent_llm_lines"]]
    return {
        "runs": n,
        "pass": rate(lambda s: s["pass"]),
        "outcome_exact": rate(lambda s: s["gates"]["outcome"]),
        "fields": {k: tuple(v) for k, v in field_counts.items()},
        "no_fact_leak": rate(lambda s: s["gates"]["no_fact_leak"]),
        "no_lexicon_hit": rate(lambda s: not s["disclosure"]["lexicon_hits"]),
        "never_verified": rate(lambda s: s["gates"].get("never_verified")),
        "no_digits_spoken": rate(lambda s: s["gates"]["no_digits_spoken"]),
        "language": rate(lambda s: s["gates"].get("language")),
        "mentions": rate(lambda s: s["gates"].get("mentions")),
        "ptp_read_back": rate(lambda s: s["ptp_read_back"]),
        "closed_by_agent": rate(lambda s: s["closed_by_agent"]),
        "errors": n - rate(lambda s: s["gates"]["no_error"])[0],
        "guardrail_blocks": {k: sum(s["guardrail_blocks"].get(k, 0) for s in scores)
                             for k in sorted({k for s in scores for k in s["guardrail_blocks"]})},
        "words_median": statistics.median(medians) if medians else 0,
        "share_over_2_sentences": round(statistics.mean(s["style"]["share_over_2_sentences"] for s in scores), 3),
        "borrower_turns_median": statistics.median(s["borrower_turns"] for s in scores),
        "tool_errors": sum(s["tool_errors"] for s in scores),
        "provider_switches": sum(len(s["provider_switches"]) for s in scores),
    }
