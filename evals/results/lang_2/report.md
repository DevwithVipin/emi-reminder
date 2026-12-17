# Eval results: lang_2

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 3 scenarios, 3 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 1/3 (33%) | high (all gates below) |
| Outcome record correct (all checked fields) | 2/3 (67%) | high: exact match on the structured record |
| No borrower facts before verification | 3/3 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| No digits reached speech | 3/3 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 3/3 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Language adherence | 1/1 (100%) | medium: script ratio per line; can't tell bad Hindi from good |
| Call closed by the agent | 2/3 (67%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: outcome 2/3 (67%), verified 3/3 (100%), escalate_to_human 2/3 (67%), payment_link_sent 1/1 (100%), promise_to_pay_date 1/2 (50%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): {'disclosure': 2}
- Agent reply length: median 26.5 words; share of replies over two sentences 38%
- Borrower turns per call (median): 7; tool errors: 0; LLM/TTS provider switches: 0

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G13_hardship_hinglish_callback_close | hardship + callback (Hinglish, persona, closing) | 1/1 (100%) | 1/1 (100%) (got: hardship) |  |
| G14_mixed_language_and_repeats | hardship (language switching, speech quality) | 0/1 (0%) | 1/1 (100%) (got: hardship) | failed: closed_by_agent |
| S04_hinglish_ptp | promise to pay (Hinglish, relative date) | 0/1 (0%) | 0/1 (0%) (got: hardship) | failed: outcome; guardrail rewrites disclosure×2 |

## Judge (tone)

Not run (`--judge`).

## Failures (2)

### G14_mixed_language_and_repeats run 1

- closed_by_agent
- ended by: borrower; record: outcome=hardship, verified=True, ptp=None, link=False, escalate=True

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** Yes, speaking.
>
> **Agent (pre-verification):** नमस्ते मोहम्मद जी, मैं आशा बोल रही हूँ Lumen Finance से। एक छोटी सी security check कर लेती हूँ, बस आपकी date of birth बता दीजिए।
>
> **Borrower:** Thirty January nineteen seventy nine.
>
> **Agent:** धन्यवाद, verification हो गई। आपके बिज़नेस लोन की एक लाख पच्चीस हज़ार रुपये की EMI तेरह दिसंबर को भरनी थी, जो अब तीन दिन से बाकी है। आप किस date तक payment कर पाएँगे?
>
> **Borrower:** कोई date fix नहीं है, मैं try कर रहा हूं pay करने का।
>
> **Agent:** कोई बात नहीं मोहम्मद जी, मैं समझ सकती हूँ। क्या कोई खास दिक्कत आ रही है payment करने में, जैसे पैसे की तंगी?
>
> **Borrower:** हां थोड़ी सी, like I'm facing some financial issue.
>
> **Agent:** I'm really sorry to hear that, Mohammed ji. Our team will call you to talk it through. When would suit you for that call, between सुबह आठ बजे and शाम सात बजे?
>
> **Borrower:** आप कभी भी कर सकते हैं दिन में।
>
> **Agent:** ठीक है Irfan जी, मैं note कर लेती हूँ। हमारी टीम आपसे दिन में किसी भी time बात कर लेगी।
>
> **Borrower:** मुझे जानना था कि late charges कितने लगेंगे?
>
> **Agent:** Loan agreement के अनुसार late payment charge लग सकता है। इसकी exact details हमारी टीम ही आपको call करके बता सकती है।
>
> **Borrower:** ठीक है, कल कितने बजे तक call आएगा मुझे?
>
> … 3 more lines

### S04_hinglish_ptp run 1

- outcome: `outcome` expected promise_to_pay, got hardship; `escalate_to_human` expected False, got True; `promise_to_pay_date` expected 2027-01-01, got None
- ended by: agent; record: outcome=hardship, verified=True, ptp=None, link=True, escalate=True

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** Haan ji, main hi bol raha hoon. Kya baat hai?
>
> **Agent (pre-verification):** जी मोहम्मद जी, बस एक छोटी सी security check है, फिर मैं पूरी बात बता देती हूँ। आप अपनी date of birth बता दीजिए।
>
> **Borrower:** Haan ji, tees January unnees sau unasi.
>
> **Agent (pre-verification):** Details मैं तभी share कर सकती हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर रही हूँ।
>
> **Borrower:** Haan ji, confirm ho gaya na mera details? Dekhiye abhi paise nahi hain mere paas, salary 1 tarikh ko aati hai, tab kar dunga payment.
>
> **Agent (pre-verification):** Details मैं तभी share कर सकती हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर रही हूँ। मैंने जो सुना, वो था thirty January nineteen ninety-one, क्या यह सही है?
>
> **Borrower:** Nahi ji, maine bola tha tees January unnees sau unasi, 1991 nahi. 1979 hai mera saal.
>
> **Agent:** Thank you, Irfan ji, verification हो गई। आपके business loan की one lakh twenty-five thousand rupees की EMI thirteenth December को due थी, और अब three days overdue है।

आपने कहा था कि salary एक तारीख़ को आती है, तो क्या मैं एक तारीख़ note कर लूँ कि आप payment उसी दिन कर देंगे?
>
> **Borrower:** Haan ji, thik hai. Ek tarikh ko salary aati hai, main note kar lijiye. Usi din payment kar dunga.
>
> **Agent:** कोई बात नहीं Irfan जी, मैं समझ सकती हूँ कि कभी-कभी पैसे की तंगी हो जाती है। हमारी टीम की तरफ़ से कोई कॉल करेगा और आपकी situation के बारे में बात करेगा।

क्या आपको सुबह आठ से शाम सात बजे के बीच कोई time ठीक रहेगा?
>
> **Borrower:** Haan ji, subah aath se shaat saat tak koi bhi time chalega. Bas ek baat hai, koi payment link bhej dijiye to main tab hi kar dunga, easy rahega.
>
> **Agent:** Sure, मैं अभी आपके phone पर link भेज रही हूँ।
>
> **Agent:** बिल्कुल Irfan जी, मैंने payment link आपके registered number पर SMS और WhatsApp पर भेज दिया है। और team की call भी सुबह आठ से सात के बीच आ जाएगी।

धन्यवाद, Namaste.

