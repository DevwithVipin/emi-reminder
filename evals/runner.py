"""Run eval scenarios: the real agent (flow, prompts, tools, guardrail, LLM chain) talks, in
text, to an LLM-simulated borrower.

    uv run python -m evals.runner                       # all scenarios, each its `runs` times
    uv run python -m evals.runner --scenarios S05 S13 --runs 1
    uv run python -m evals.runner --judge               # also score tone with the judge model

Each conversation is saved as JSON under evals/results/<run_id>/, then summarised in
report.md (see evals/report.py). Needs MISTRAL_API_KEY (agent) and NVIDIA_API_KEY (simulated
borrower and judge), or whatever LLM_CHAIN names.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
import zlib
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

from loguru import logger
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies

from evals.asr_noise import AsrNoise
from evals.llm_client import ChatClient
from evals.metrics import caller_language
from evals.scenario import EVAL_TODAY, Scenario, load_scenarios
from evals.simulator import SimulatedBorrower, borrower_for, split_hangup
from lumen_agent.config import PROJECT_ROOT, TIMEZONE, Settings, get_settings
from lumen_agent.data import BorrowerRepository
from lumen_agent.pipeline import CallSession
from lumen_agent.store import OutcomeStore
from lumen_agent.textmode import TextInput, TextSpeech
from lumen_agent.tools.payment_link import MockPaymentLinkService

RESULTS_DIR = PROJECT_ROOT / "evals" / "results"
EVAL_CLOCK_START = dtime(11, 0)  # the call "happens" at 11 a.m. India time on EVAL_TODAY
REPLY_TIMEOUT_S = 90.0
KEPT_EVENTS = {"tool", "guardrail", "language", "provider_switch", "node", "verified", "payment_link", "error"}


def seed_for(scenario_id: str, run: int) -> int:
    return zlib.crc32(f"{scenario_id}#{run}".encode())


async def run_conversation(
    scenario: Scenario,
    run: int,
    settings: Settings,
    borrower_factory,  # (scenario) -> object with async reply(agent_text) -> str
    *,
    llm=None,  # tests pass a ScriptedLLM; None builds the configured chain
    out_dir: Path | None = None,
    write_notes: bool = True,
    reply_timeout_s: float = REPLY_TIMEOUT_S,
    quiet_s: float = 0.8,
) -> dict:
    seed = seed_for(scenario.id, run)
    borrower = BorrowerRepository().get(scenario.borrower_id)
    text_in, speech = TextInput(), TextSpeech(quiet_s=quiet_s)
    noise = AsrNoise(scenario.asr_noise, seed)
    sim = borrower_factory(scenario)

    t0 = time.monotonic()
    clock0 = datetime.combine(EVAL_TODAY, EVAL_CLOCK_START, TIMEZONE)
    events: list[dict] = []

    async def on_ui(kind: str, data: dict) -> None:
        if kind in KEPT_EVENTS:
            events.append({"t": round(time.monotonic() - t0, 2), "kind": kind, "data": data})

    session = CallSession(
        borrower=borrower,
        settings=settings,
        today=EVAL_TODAY,
        input_processor=text_in,
        output_processor=speech,
        turn_strategies=ExternalUserTurnStrategies(),
        llm=llm,
        payment_links=MockPaymentLinkService(
            settings.payment_link_latency_range, scenario.payment_link_failure_rate, random.Random(seed)
        ),
        store=OutcomeStore(out_dir) if out_dir else None,
        on_ui_event=on_ui,
        write_notes=write_notes,
        enable_idle=False,  # the simulator always answers; silence handling is unit-tested
        now_fn=lambda: clock0 + timedelta(seconds=time.monotonic() - t0),
    )

    # Lines are marked before/after verification in stream order, as the guardrail judges them.
    speech.verified_fn = lambda: session.state.verified
    transcript: list[dict] = []
    seen = 0

    def collect_agent_lines() -> str:
        nonlocal seen
        new = speech.spoken[seen:]
        seen = len(speech.spoken)
        for line in new:
            transcript.append({
                "speaker": "agent",
                "kind": line.kind,
                "text": line.text,
                "t": round(line.at - t0, 2),
                "pre_verification": not line.verified,
            })
        return " ".join(line.text for line in new)

    ended_by, error = "max_turns", None
    task = asyncio.create_task(session.run())
    try:
        await asyncio.sleep(0.3)
        await session.start()
        if not await speech.wait_until_done(reply_timeout_s):
            raise TimeoutError("agent did not finish its greeting")
        for _ in range(scenario.max_turns):
            agent_text = collect_agent_lines()
            if speech.ended.is_set():
                ended_by = "agent"
                break
            words, hung_up = split_hangup(await sim.reply(agent_text))
            if words:
                heard = noise.apply(words)
                transcript.append({"speaker": "borrower", "text": words, "heard": heard, "t": round(time.monotonic() - t0, 2)})
                await text_in.say(heard, caller_language(heard))
                speech.expect_reply()
                if not await speech.wait_until_done(reply_timeout_s):
                    ended_by = "timeout"
                    break
            if hung_up:
                collect_agent_lines()
                ended_by = "agent" if speech.ended.is_set() else "borrower"
                break
        collect_agent_lines()
        if not speech.ended.is_set():
            await session.hang_up()
        await asyncio.wait_for(session.finished.wait(), 60)
        await asyncio.wait_for(task, 30)
    except Exception as e:
        logger.exception(f"{scenario.id} run {run} failed")
        ended_by, error = "error", repr(e)
    finally:
        if not task.done():
            await session.worker.cancel(reason="eval cleanup")
            try:
                await asyncio.wait_for(task, 15)
            except Exception:
                pass
    record = session.record or (await session.finalize())
    collect_agent_lines()

    result = {
        "scenario_id": scenario.id,
        "run": run,
        "seed": seed,
        "borrower_id": scenario.borrower_id,
        "duration_s": round(time.monotonic() - t0, 1),
        "ended_by": ended_by,
        "error": error,
        "llm": session.llm_names,
        "record": record.model_dump(mode="json"),
        "transcript": transcript,
        "events": events,
        "tool_calls": [
            {"name": c.name, "args": c.redacted_args(), "result": c.result, "ms": c.duration_ms, "error": c.error}
            for c in session.flow.tool_calls
        ],
        "asr_changes": noise.changes,
    }
    if out_dir:
        path = out_dir / f"{scenario.id}__r{run}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


async def run_suite(scenarios: list[Scenario], settings: Settings, out_dir: Path, *, runs: int | None,
                    parallel: int, judge: bool, write_notes: bool) -> list[dict]:
    from evals.judge import Judge

    sim_client = ChatClient(settings, settings.sim_model, temperature=0.8, max_tokens=150)
    judge_obj = Judge(ChatClient(settings, settings.judge_model, temperature=0.0, max_tokens=600)) if judge else None
    jobs = [(s, r) for s in scenarios for r in range(1, (runs or s.runs) + 1)]
    sem = asyncio.Semaphore(parallel)
    results: list[dict] = []

    async def one(s: Scenario, r: int) -> None:
        async with sem:
            logger.info(f"▶ {s.id} run {r}")
            res = await run_conversation(
                s, r, settings, lambda sc: borrower_for(sc, sim_client), out_dir=out_dir, write_notes=write_notes
            )
            if judge_obj and res["error"] is None:
                try:
                    res["judge"] = await judge_obj.score(s, res)
                except Exception as e:
                    res["judge"] = {"error": repr(e)}
                (out_dir / f"{s.id}__r{r}.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            rec = res["record"]
            logger.info(f"■ {s.id} run {r}: outcome={rec['outcome']} verified={rec['verified']} ended_by={res['ended_by']}")
            results.append(res)

    await asyncio.gather(*(one(s, r) for s, r in jobs))
    return results


def _voice_server_running(port: int = 7860) -> bool:
    import socket

    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenarios", nargs="*", help="scenario ids or prefixes, e.g. S01 S13 (default: all)")
    p.add_argument("--suite", choices=["scenarios", "golden", "all"], default="scenarios",
                   help="designed scenarios, the golden set of real-call failures, or both")
    p.add_argument("--runs", type=int, help="runs per scenario (default: each scenario's own)")
    p.add_argument("--parallel", type=int, default=2, help="conversations at once (rate limits apply anyway)")
    p.add_argument("--judge", action="store_true", help="score tone with the judge model")
    p.add_argument("--no-notes", action="store_true", help="skip the LLM-written notes field")
    p.add_argument("--llm-chain", help="agent LLM chain for this run (default: EVAL_LLM_CHAIN, i.e. nvidia)")
    p.add_argument("--name", help="results folder name (default: a timestamp)")
    p.add_argument("--nvidia-rpm", type=int, default=15,
                   help="NVIDIA requests per minute for this run (default 15, leaving headroom for live calls)")
    p.add_argument("--allow-live", action="store_true",
                   help="run even if the voice server is up (they share the NVIDIA quota)")
    args = p.parse_args()

    # The voice server and the evals are separate processes with separate rate limiters, but one
    # NVIDIA quota. A full pass at the shared limit got live calls HTTP 429 on every turn
    # (2026-12-17), ending them with technical_failure. So: a lower budget, and no overlap.
    from lumen_agent.services import rate_limit

    rate_limit.LIMITS["nvidia"] = (args.nvidia_rpm, 60.0)
    if not args.allow_live and _voice_server_running():
        raise SystemExit(
            "The voice server is running on :7860 and shares the NVIDIA quota with the evals; live calls "
            "would get HTTP 429. Stop it (or pass --allow-live) and run again."
        )

    settings = get_settings()
    # Evals use their own chain (EVAL_LLM_CHAIN, default nvidia), so they never spend the live
    # agent's quota (LLM_CHAIN, e.g. groq).
    settings = settings.model_copy(update={"llm_chain": args.llm_chain or settings.eval_llm_chain})
    scenarios = load_scenarios(args.scenarios, args.suite)
    if not scenarios:
        raise SystemExit("No scenarios matched")
    missing = [] if settings.secret("nvidia") else ["NVIDIA_API_KEY (simulated borrower, judge)"]
    if not any(settings.secret(p) for p in settings.llm_providers if p != "gemini") and not settings.secret("google"):
        missing.append(f"a key for one of LLM_CHAIN={settings.llm_chain} (the agent)")
    if missing:
        raise SystemExit("Missing in .env: " + "; ".join(missing) + ". See .env.example.")
    run_id = args.name or datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = RESULTS_DIR / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "run.json").write_text(json.dumps({
        "run_id": run_id,
        "eval_today": EVAL_TODAY.isoformat(),
        "llm_chain": settings.llm_chain,
        "sim_model": settings.sim_model,
        "judge_model": settings.judge_model if args.judge else None,
        "scenarios": [s.id for s in scenarios],
        "runs_override": args.runs,
        "started_at": datetime.now(TIMEZONE).isoformat(timespec="seconds"),
    }, indent=2), encoding="utf-8")

    asyncio.run(run_suite(scenarios, settings, out_dir, runs=args.runs, parallel=args.parallel,
                          judge=args.judge, write_notes=not args.no_notes))
    from evals.report import write_report

    path = write_report(out_dir)
    print(f"Results: {out_dir}\nReport:  {path}")


if __name__ == "__main__":
    main()
