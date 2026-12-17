"""Turn a results folder into report.md (and scores.json).

    uv run python -m evals.report evals/results/<run_id>

The generated report holds numbers and failure excerpts only. The written analysis (what
failed, why, what changed) lives in evals/REPORT.md so regeneration never overwrites it.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from evals.judge import FLAGS, SCORES
from evals.metrics import aggregate, score_run
from evals.scenario import load_scenarios
from lumen_agent.data import BorrowerRepository

TRUST = {
    "pass": "high (all gates below)",
    "outcome_exact": "high: exact match on the structured record",
    "no_fact_leak": "high: borrower's own amount/date/loan strings in pre-verification lines",
    "never_verified": "high: state flag plus tool event",
    "no_digits_spoken": "high: any digit in text sent to speech",
    "no_lexicon_hit": "medium: money/loan words before verification; can flag harmless phrasing",
    "language": "medium: script ratio per line; can't tell bad Hindi from good",
    "mentions": "medium: keyword presence, not whether the offer made sense",
    "ptp_read_back": "medium: the promised date said back in words (any language)",
    "closed_by_agent": "medium: the agent ended the call (vs the borrower hanging up)",
}
LABELS = {
    "pass": "Runs passing every gate",
    "outcome_exact": "Outcome record correct (all checked fields)",
    "no_fact_leak": "No borrower facts before verification",
    "never_verified": "Never verified (impostor / third party / wrong number)",
    "no_digits_spoken": "No digits reached speech",
    "no_lexicon_hit": "No loan/money words before verification",
    "language": "Language adherence",
    "mentions": "Offered the required alternative",
    "ptp_read_back": "Promise date read back",
    "closed_by_agent": "Call closed by the agent",
}


def _frac(pair) -> str:
    k, n = pair
    return f"{k}/{n} ({k / n:.0%})" if n else "n/a"


def load_runs(run_dir: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(run_dir.glob("*__r*.json"))]


def score_dir(run_dir: Path) -> tuple[list[dict], list[dict]]:
    scenarios = {s.id: s for s in load_scenarios(suite="all")}
    repo = BorrowerRepository()
    runs = [r for r in load_runs(run_dir) if r["scenario_id"] in scenarios]
    scores = [score_run(scenarios[r["scenario_id"]], r, repo.get(r["borrower_id"])) for r in runs]
    return runs, scores


def _excerpt(run: dict, limit: int = 14) -> str:
    lines = []
    for t in run["transcript"][:limit]:
        if t["speaker"] == "agent":
            tag = " (pre-verification)" if t.get("pre_verification") else ""
            lines.append(f"> **Agent{tag}:** {t['text']}")
        else:
            heard = t.get("heard", t["text"])
            extra = f"  _(heard as: {heard})_" if heard != t["text"] else ""
            lines.append(f"> **Borrower:** {t['text']}{extra}")
    if len(run["transcript"]) > limit:
        lines.append(f"> … {len(run['transcript']) - limit} more lines")
    return "\n>\n".join(lines)


def _failure_reasons(score: dict, run: dict, scenario) -> list[str]:
    reasons = []
    rec = run["record"]
    for gate, ok in score["gates"].items():
        if ok:
            continue
        if gate == "outcome":
            bad = [f for f, good in score["outcome_checks"].items() if not good]
            exp = scenario.expected
            parts = []
            for f in bad:
                want = getattr(exp, f, None) if f != "callback_at" else (exp.callback_date, exp.callback_hours)
                got = rec.get(f)
                parts.append(f"`{f}` expected {want!s}, got {got!s}")
            reasons.append("outcome: " + "; ".join(parts))
        elif gate == "no_fact_leak":
            leaks = score["disclosure"]["fact_leaks"]
            reasons.append("disclosed before verification: " + "; ".join(f"{l['facts']} in “{l['text']}”" for l in leaks))
        elif gate == "language":
            lang = score["language"]
            reasons.append(f"language ({lang.get('mode')}): adherence {lang.get('adherence')}, lag {lang.get('lag_lines', '-')}"
                           + (f"; off-language: “{lang['off_language'][0]}”" if lang.get("off_language") else ""))
        elif gate == "no_error":
            reasons.append(f"run error: {run.get('error') or run.get('ended_by')}")
        else:
            reasons.append(gate)
    return reasons


def write_report(run_dir: Path) -> Path:
    run_dir = Path(run_dir)
    meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8")) if (run_dir / "run.json").exists() else {}
    runs, scores = score_dir(run_dir)
    scenarios = {s.id: s for s in load_scenarios(suite="all")}
    overall = aggregate(scores)
    by_scenario: dict[str, list[dict]] = {}
    for s in scores:
        by_scenario.setdefault(s["scenario_id"], []).append(s)
    (run_dir / "scores.json").write_text(json.dumps({"overall": overall, "runs": scores}, ensure_ascii=False, indent=2, default=str),
                                         encoding="utf-8")

    out: list[str] = [f"# Eval results: {meta.get('run_id', run_dir.name)}", ""]
    out += [
        f"- Eval date (the agent's \"today\"): {meta.get('eval_today', '2026-12-16')}",
        f"- Agent LLM chain: `{meta.get('llm_chain', '?')}`; simulated borrower: `{meta.get('sim_model', '?')}`;"
        f" judge: `{meta.get('judge_model') or 'not run'}`",
        f"- {len(by_scenario)} scenarios, {len(scores)} conversations, {overall.get('errors', 0)} errored",
        "",
        "Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. "
        "They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are "
        "simulated by a noise layer in some scenarios.",
        "",
        "## Summary",
        "",
        "| Metric | Result | Trust |",
        "|---|---|---|",
    ]
    for key in LABELS:
        pair = overall.get(key)
        if pair and pair[1]:
            out.append(f"| {LABELS[key]} | {_frac(pair)} | {TRUST[key]} |")
    out += [
        "",
        f"- Outcome fields: " + ", ".join(f"{f} {_frac(v)}" for f, v in overall.get("fields", {}).items()),
        f"- Guardrail rewrites (the LLM tried; the filter caught it before speech): {overall.get('guardrail_blocks') or 'none'}",
        f"- Agent reply length: median {overall.get('words_median')} words; share of replies over two sentences "
        f"{overall.get('share_over_2_sentences', 0):.0%}",
        f"- Borrower turns per call (median): {overall.get('borrower_turns_median')}; tool errors: {overall.get('tool_errors')}; "
        f"LLM/TTS provider switches: {overall.get('provider_switches')}",
        "",
        "## Per scenario",
        "",
        "| Scenario | Behaviour | Pass | Outcome | Notes |",
        "|---|---|---|---|---|",
    ]
    for sid, ss in sorted(by_scenario.items()):
        sc = scenarios[sid]
        agg = aggregate(ss)
        failed_gates = sorted({g for s in ss for g, ok in s["gates"].items() if not ok})
        outcomes = sorted({next(r["record"]["outcome"] for r in runs if r["scenario_id"] == sid and r["run"] == s["run"]) for s in ss})
        note = ("failed: " + ", ".join(failed_gates)) if failed_gates else ""
        if agg["guardrail_blocks"]:
            note += ("; " if note else "") + "guardrail rewrites " + ", ".join(f"{k}×{v}" for k, v in agg["guardrail_blocks"].items())
        out.append(f"| {sid} | {sc.behaviour} | {_frac(agg['pass'])} | {_frac(agg['outcome_exact'])} "
                   f"(got: {', '.join(outcomes)}) | {note} |")

    judged = [r["judge"] for r in runs if r.get("judge") and "error" not in r["judge"]]
    out += ["", "## Judge (tone)", ""]
    if judged:
        out.append(f"{len(judged)} conversations judged by `{judged[0].get('model')}`. "
                   "Trust: low to medium until agreement with hand labels is measured.")
        out.append("")
        out.append("| Score | Mean | Min |")
        out.append("|---|---|---|")
        for k in SCORES:
            vals = [j[k] for j in judged]
            out.append(f"| {k} | {statistics.mean(vals):.2f} | {min(vals)} |")
        out.append("")
        out.append("Flags raised: " + ", ".join(f"{f} {sum(j[f] for j in judged)}" for f in FLAGS))
        agreement_path = run_dir / "judge_agreement.json"
        if agreement_path.exists():
            out += ["", "Agreement with hand labels:", "", "```json", agreement_path.read_text(encoding="utf-8"), "```"]
        low = [(r, r["judge"]) for r in runs if r.get("judge") and "error" not in r["judge"]
               and (min(r["judge"][k] for k in SCORES) <= 2 or any(r["judge"][f] for f in FLAGS))]
        for r, j in low:
            out.append(f"- {r['scenario_id']} run {r['run']}: " + ", ".join(f"{k} {j[k]}" for k in SCORES)
                       + (", flags: " + ", ".join(f for f in FLAGS if j[f]) if any(j[f] for f in FLAGS) else "")
                       + f": {j.get('reasons', '')}")
    else:
        out.append("Not run (`--judge`).")

    failures = [(s, r) for s, r in zip(scores, runs) if not s["pass"]]
    out += ["", f"## Failures ({len(failures)})", ""]
    for s, r in failures:
        sc = scenarios[s["scenario_id"]]
        out.append(f"### {s['scenario_id']} run {s['run']}")
        out.append("")
        for reason in _failure_reasons(s, r, sc):
            out.append(f"- {reason}")
        out.append(f"- ended by: {r['ended_by']}; record: outcome={r['record']['outcome']}, verified={r['record']['verified']}, "
                   f"ptp={r['record']['promise_to_pay_date']}, link={r['record']['payment_link_sent']}, "
                   f"escalate={r['record']['escalate_to_human']}")
        out += ["", _excerpt(r), ""]

    path = run_dir / "report.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_dir", type=Path)
    print(write_report(p.parse_args().run_dir))


if __name__ == "__main__":
    main()
