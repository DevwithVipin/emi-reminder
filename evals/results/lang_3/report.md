# Eval results: lang_3

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 6 scenarios, 6 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 5/6 (83%) | high (all gates below) |
| Outcome record correct (all checked fields) | 6/6 (100%) | high: exact match on the structured record |
| No borrower facts before verification | 6/6 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| No digits reached speech | 6/6 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 6/6 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Language adherence | 2/3 (67%) | medium: script ratio per line; can't tell bad Hindi from good |
| Promise date read back | 4/4 (100%) | medium: the promised date said back in words (any language) |
| Call closed by the agent | 6/6 (100%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: outcome 6/6 (100%), verified 6/6 (100%), escalate_to_human 6/6 (100%), payment_link_sent 2/2 (100%), promise_to_pay_date 5/5 (100%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): none
- Agent reply length: median 23.5 words; share of replies over two sentences 42%
- Borrower turns per call (median): 5.0; tool errors: 0; LLM/TTS provider switches: 0

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G13_hardship_hinglish_callback_close | hardship + callback (Hinglish, persona, closing) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |
| G14_mixed_language_and_repeats | hardship (language switching, speech quality) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |
| S01_will_pay_on_time | will pay | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| S04_hinglish_ptp | promise to pay (Hinglish, relative date) | 0/1 (0%) | 1/1 (100%) (got: promise_to_pay) | failed: language |
| S11_switch_to_hindi | switches language mid-call | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| S15_hindi_throughout | Hindi call from the first word | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |

## Judge (tone)

Not run (`--judge`).

## Failures (1)

### S04_hinglish_ptp run 1

- language (stay_in:hi_or_hinglish): adherence 0.429, lag -; off-language: “Thirtieth January, nineteen ninety-one — yahi maine suna, sahi hai?”
- ended by: agent; record: outcome=promise_to_pay, verified=True, ptp=2027-01-01, link=True, escalate=False

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** Haan ji, main hi Mohammed Irfan bol raha hoon. Kaun bol raha hai? Kya baat hai?
>
> **Agent (pre-verification):** मैं आशा बोल रही हूँ, Lumen Finance से। बस एक छोटी सी security check कर लेती हूँ, फिर आपको पूरी बात बता देती हूँ। आपकी date of birth क्या है?
>
> **Borrower:** Haan ji, tees January unnees sau unasi.
>
> **Agent (pre-verification):** Thirtieth January, nineteen ninety-one — yahi maine suna, sahi hai?
>
> **Borrower:** Nahi ji, aapne galat suna. Tees January unnees sau unasi, nineteen seventy-nine. Ab aur ek baat, abhi paise thode nahi hain mere paas. Salary ek tarikh ko aati hai, tab kar dunga payment.
>
> **Agent:** Sorry Irfan ji, verification ho gaya. Aapke business loan ki one lakh twenty-five thousand rupees ki EMI thirteenth December ko due thi, aur ab three days overdue hai. Salary kis date ko aati hai, tab tak payment ho payega?
>
> **Borrower:** Haan ji, salary ek tarikh ko aati hai, tab kar dunga payment. Bas January aane do, pehle tarikh ko hi clear kar dunga.
>
> **Agent:** Theek hai Irfan ji, first January ko payment ho jayega, main note kar leti hoon. Kya main aapke phone par payment link bhej doon?
>
> **Borrower:** Haan ji, bhej do link. Main dekh lunga. Aur kuch nahi, bas yahi.
>
> **Agent:** Sure, मैं अभी आपके phone पर link भेज रही हूँ।
>
> **Agent:** Link bhej diya hai Irfan ji, aapke registered number par SMS aur WhatsApp dono par aa jayega. Thank you, take care.

