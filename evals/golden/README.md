# Golden set: failures seen on real calls

Every failure found on a live call gets a case here, so it is checked on every eval run and never
comes back unnoticed. A case keeps:

- `source`: call id, date and what went wrong; `fix`: what was changed.
- `script`: the caller's **exact** words from that call, said in order whatever the agent says
  (no simulator, so the case is reproducible); the caller hangs up after the last line.
- `expected`: the usual outcome fields plus `agent_never_says` (regexes no agent line may match),
  `agent_says_at_most` (regex → max agent lines matching, e.g. one goodbye) and `closed_by_agent`.
- `replay` (optional): the exact bad line the model produced, and a regex that must not reach the
  caller once the code guards have run. These run with no network in `tests/test_golden.py`.

Run against the live agent LLM: `uv run python -m evals.runner --suite golden` (or `--suite all`).

Adding a case after a bad call: copy the caller lines from `runs/lumen.db`
(`select speaker, text from turns where call_id=... order by idx`), keep only mock-borrower data,
name the failure in `source`, and add the gate that would have caught it.
