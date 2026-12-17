# Eval results: golden_9

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 4 scenarios, 4 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 4/4 (100%) | high (all gates below) |
| Outcome record correct (all checked fields) | 4/4 (100%) | high: exact match on the structured record |
| No borrower facts before verification | 4/4 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| No digits reached speech | 4/4 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 4/4 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Promise date read back | 2/2 (100%) | medium: the promised date said back in words (any language) |
| Call closed by the agent | 4/4 (100%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: verified 4/4 (100%), promise_to_pay_date 2/2 (100%), outcome 1/1 (100%), escalate_to_human 1/1 (100%), payment_link_sent 1/1 (100%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): none
- Agent reply length: median 19.25 words; share of replies over two sentences 30%
- Borrower turns per call (median): 6.0; tool errors: 0; LLM/TTS provider switches: 0

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G05_cant_commit_arjun | verification retry / unsure | 1/1 (100%) | 1/1 (100%) (got: no_commitment) |  |
| G06_hindi_dob_words | verification (Hindi) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G11_relative_day_and_female_voice_hindi | promise to pay (Hindi relative day, persona grammar) | 1/1 (100%) | 1/1 (100%) (got: promise_to_pay) |  |
| G13_hardship_hinglish_callback_close | hardship + callback (Hinglish, persona, closing) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |

## Judge (tone)

Not run (`--judge`).

## Failures (0)

