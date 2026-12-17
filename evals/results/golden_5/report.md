# Eval results: golden_5

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 0 scenarios, 0 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|

- Outcome fields: 
- Guardrail rewrites (the LLM tried; the filter caught it before speech): none
- Agent reply length: median None words; share of replies over two sentences 0%
- Borrower turns per call (median): None; tool errors: None; LLM/TTS provider switches: None

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|

## Judge (tone)

Not run (`--judge`).

## Failures (0)

