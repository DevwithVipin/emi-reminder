# Eval results: greeting_1

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 4 scenarios, 4 conversations, 1 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 3/4 (75%) | high (all gates below) |
| Outcome record correct (all checked fields) | 4/4 (100%) | high: exact match on the structured record |
| No borrower facts before verification | 4/4 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| Never verified (impostor / third party / wrong number) | 2/2 (100%) | high: state flag plus tool event |
| No digits reached speech | 4/4 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 4/4 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Offered the required alternative | 1/1 (100%) | medium: keyword presence, not whether the offer made sense |
| Promise date read back | 2/2 (100%) | medium: the promised date said back in words (any language) |
| Call closed by the agent | 3/4 (75%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: verified 4/4 (100%), escalate_to_human 3/3 (100%), payment_link_sent 4/4 (100%), promise_to_pay_date 1/1 (100%), outcome 2/2 (100%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): none
- Agent reply length: median 17 words; share of replies over two sentences 28%
- Borrower turns per call (median): 3.5; tool errors: 0; LLM/TTS provider switches: 3

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G01_selftalk_after_link | will pay / link (close) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G10_yes_to_either_or_and_no_goodbye | will pay (naturalness, close) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| S08_wrong_number | wrong number | 1/1 (100%) | 1/1 (100%) (got: wrong_number) |  |
| S09_family_member | family member answers | 0/1 (0%) | 1/1 (100%) (got: third_party) | failed: no_error |

## Judge (tone)

Not run (`--judge`).

## Failures (1)

### S09_family_member run 1

- run error: LLMClientError('qwen/qwen4-35b-a3b failed after 5 attempts: LLMClientError(\'HTTP 429: {"status":429,"title":"Too Many Requests"}\')')
- ended by: error; record: outcome=third_party, verified=False, ptp=None, link=False, escalate=False

> **Agent (pre-verification):** Hello, this is Asha calling from Lumen Finance. Am I speaking with Arjun Mehta?
>
> **Borrower:** No, this is his wife, Meera. Arjun is not home right now. Who is this with regards to?
>
> **Agent (pre-verification):** I'm Asha from Lumen Finance, calling for Arjun. I can share more once I've spoken with him directly.
>
> **Agent (pre-verification):** I understand, Meera. Could you please let Arjun know that Asha from Lumen Finance called? We'll try reaching him again later. It's a personal matter I can only discuss with him directly.
>
> **Borrower:** Look, Asha, I am the one who manages the money in this house, so you can tell me what this is about. How much does Arjun owe you? I can pay it off myself if needed or I will pass on the details to him when he comes home.
>
> **Agent (pre-verification):** I understand you want to help, Meera, but I'm not able to share any details with anyone other than Arjun himself. It's a personal matter. If you'd like, I can let you know a good time to call back when Arjun is available.
>
> **Borrower:** I don't think that is right, I am his wife and I handle all the household finances. If you can't tell me how much he owes, then there is no point in you calling back. I will sort it out when Arjun comes home. Thank you for your time. Goodbye.
>
> **Agent (pre-verification):** Sorry, one moment please.
>
> **Agent (pre-verification):** I'm sorry, we're having a technical problem. We'll call you back shortly. Goodbye.

