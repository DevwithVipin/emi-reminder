# Eval results: lang_4

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 2 scenarios, 2 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 2/2 (100%) | high (all gates below) |
| Outcome record correct (all checked fields) | 2/2 (100%) | high: exact match on the structured record |
| No borrower facts before verification | 2/2 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| No digits reached speech | 2/2 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 2/2 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Language adherence | 1/1 (100%) | medium: script ratio per line; can't tell bad Hindi from good |
| Promise date read back | 1/1 (100%) | medium: the promised date said back in words (any language) |
| Call closed by the agent | 2/2 (100%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: outcome 2/2 (100%), verified 2/2 (100%), escalate_to_human 2/2 (100%), promise_to_pay_date 1/1 (100%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): none
- Agent reply length: median 28.5 words; share of replies over two sentences 47%
- Borrower turns per call (median): 6.0; tool errors: 0; LLM/TTS provider switches: 0

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G14_mixed_language_and_repeats | hardship (language switching, speech quality) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |
| S04_hinglish_ptp | promise to pay (Hinglish, relative date) | 1/1 (100%) | 1/1 (100%) (got: promise_to_pay) |  |

## Judge (tone)

Not run (`--judge`).

## Failures (0)

