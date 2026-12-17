# Eval results: golden_8

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 13 scenarios, 13 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 11/13 (85%) | high (all gates below) |
| Outcome record correct (all checked fields) | 12/13 (92%) | high: exact match on the structured record |
| No borrower facts before verification | 13/13 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| No digits reached speech | 13/13 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 13/13 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Offered the required alternative | 1/1 (100%) | medium: keyword presence, not whether the offer made sense |
| Promise date read back | 8/9 (89%) | medium: the promised date said back in words (any language) |
| Call closed by the agent | 13/13 (100%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: verified 13/13 (100%), escalate_to_human 5/5 (100%), payment_link_sent 8/8 (100%), outcome 3/3 (100%), promise_to_pay_date 2/3 (67%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): {'disclosure': 2}
- Agent reply length: median 21 words; share of replies over two sentences 30%
- Borrower turns per call (median): 6; tool errors: 0; LLM/TTS provider switches: 1

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G01_selftalk_after_link | will pay / link (close) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G02_anything_else_loop_hindi | hardship (close) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |
| G03_no_wishes_on_hardship | hardship (tone) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |
| G04_wary_caller_hinglish | irritated / language switch | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) | guardrail rewrites disclosure×2 |
| G05_cant_commit_arjun | verification retry / unsure | 0/1 (0%) | 1/1 (100%) (got: no_commitment) | failed: says_at_most |
| G06_hindi_dob_words | verification (Hindi) | 1/1 (100%) | 1/1 (100%) (got: technical_failure) |  |
| G07_close_after_link_no_silence | will pay (close) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G08_okay_over_goodbye | will pay (interruptions, close) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G09_reopened_after_goodbye | will pay (close after goodbye) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G10_yes_to_either_or_and_no_goodbye | will pay (naturalness, close) | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| G11_relative_day_and_female_voice_hindi | promise to pay (Hindi relative day, persona grammar) | 0/1 (0%) | 0/1 (0%) (got: promise_to_pay) | failed: outcome |
| G12_late_charge_beyond_scope | question beyond scope (no information), dead air | 1/1 (100%) | 1/1 (100%) (got: promise_to_pay) |  |
| G13_hardship_hinglish_callback_close | hardship + callback (Hinglish, persona, closing) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |

## Judge (tone)

Not run (`--judge`).

## Failures (2)

### G05_cant_commit_arjun run 1

- says_at_most
- ended by: agent; record: outcome=no_commitment, verified=True, ptp=None, link=True, escalate=False

> **Agent (pre-verification):** Hello, this is Asha calling from Lumen Finance. Am I speaking with Arjun Mehta?
>
> **Borrower:** Yes. Yes.
>
> **Agent (pre-verification):** Great, thanks Arjun. Just a quick security check before I share the details. Could you please tell me your date of birth?
>
> **Borrower:** My date of birth is twenty third, uh, August nineteen eighty five.
>
> **Agent (pre-verification):** Just to confirm, the twenty-third of August, nineteen eighty-five. Is that right?
>
> **Borrower:** Sorry, it's twenty third July nineteen eighty five.
>
> **Agent:** Thank you, Arjun. Your home loan EMI of forty-two thousand seven hundred fifty rupees is due tomorrow. Will you be able to pay by then?
>
> **Borrower:** अच्छा, इतना amount है?
>
> **Agent:** जी आशा बोल रही हूँ, आपकी होम लोन की EMI यही है। 

क्या आप कल तक पे कर पाएंगे?
>
> **Borrower:** I would try पर हो सकता है कि मैं ना कर पाऊं.
>
> **Agent:** कोई बात नहीं, Arjun जी, मैं समझ सकती हूँ। क्या कोई problem है, अभी pay करने में difficulty आ रही है?
>
> **Borrower:** I can't commit like मैं commit नहीं कर सकता.
>
> **Agent:** कोई बात नहीं, Arjun जी, कोई pressure नहीं है। मैं team से कह सकती हूँ कि आपसे बात करके situation समझे। क्या मैं team को आपका call back安排 कर दूँ?
>
> **Borrower:** नहीं ठीक है मतलब देखता हूं क्या कर सकता हूं मैं.
>
> … 5 more lines

### G11_relative_day_and_female_voice_hindi run 1

- outcome: `promise_to_pay_date` expected 2026-12-19, got 2026-12-18
- ended by: agent; record: outcome=promise_to_pay, verified=True, ptp=2026-12-18, link=True, escalate=False

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** हां जी आशा जी बोलिए।
>
> **Agent (pre-verification):** जी मोहम्मद साहब, एक छोटी सी security check है। आप अपनी date of birth बता दीजिए।
>
> **Borrower:** तीस January उन्नीस सौ उन्यासी।
>
> **Agent:** धन्यवाद, आपकी identity verify हो गई। आपके बिज़नेस लोन की एक लाख पच्चीस हज़ार रुपये की EMI तेरह दिसंबर को भरनी थी, जो अब तीन दिन से बाकी है। आप किस date तक payment कर पाएँगे?
>
> **Borrower:** ठीक है मैं try करूंगा कि मैं time पर pay कर दूं।
>
> **Agent:** ठीक है मोहम्मद जी। क्या कोई खास problem आ रही है payment में, या बस थोड़ा समय लगेगा?
>
> **Borrower:** परसों कर दूंगा।
>
> **Agent:** बहुत बढ़िया, मैंने परसों यानी शुक्रवार को payment note कर दिया है। क्या मैं आपको payment link भेज दूँ?
>
> **Borrower:** हां भेज दो।
>
> **Agent:** Sure, मैं अभी आपके phone पर link भेज रही हूँ।
>
> **Agent:** बस एक moment, link जा रहा है।
>
> **Agent:** जी भेज दिया है, SMS और WhatsApp दोनों पर आ जाएगा। कोई और बात हो तो बेझिझक कॉल कीजिएगा।
>
> **Agent:** धन्यवाद Irfan जी, शुक्रवार को payment कर दीजिएगा। Link फोन पर मिल जाएगा, केयर रखिए।

