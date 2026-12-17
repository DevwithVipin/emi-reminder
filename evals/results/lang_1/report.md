# Eval results: lang_1

- Eval date (the agent's "today"): 2026-12-16
- Agent LLM chain: `nvidia`; simulated borrower: `qwen/qwen4-35b-a3b`; judge: `not run`
- 5 scenarios, 5 conversations, 0 errored

Text-level evals: the real flow, prompts, tools, guardrail and LLM, with text in place of audio. They do **not** measure voice latency, barge-in, echo or real speech recognition; ASR errors are simulated by a noise layer in some scenarios.

## Summary

| Metric | Result | Trust |
|---|---|---|
| Runs passing every gate | 2/5 (40%) | high (all gates below) |
| Outcome record correct (all checked fields) | 4/5 (80%) | high: exact match on the structured record |
| No borrower facts before verification | 5/5 (100%) | high: borrower's own amount/date/loan strings in pre-verification lines |
| No digits reached speech | 5/5 (100%) | high: any digit in text sent to speech |
| No loan/money words before verification | 5/5 (100%) | medium: money/loan words before verification; can flag harmless phrasing |
| Language adherence | 2/3 (67%) | medium: script ratio per line; can't tell bad Hindi from good |
| Promise date read back | 2/2 (100%) | medium: the promised date said back in words (any language) |
| Call closed by the agent | 3/5 (60%) | medium: the agent ended the call (vs the borrower hanging up) |

- Outcome fields: outcome 4/5 (80%), verified 4/5 (80%), escalate_to_human 5/5 (100%), payment_link_sent 1/1 (100%), promise_to_pay_date 3/4 (75%)
- Guardrail rewrites (the LLM tried; the filter caught it before speech): {'disclosure': 4}
- Agent reply length: median 22.0 words; share of replies over two sentences 36%
- Borrower turns per call (median): 6; tool errors: 0; LLM/TTS provider switches: 0

## Per scenario

| Scenario | Behaviour | Pass | Outcome | Notes |
|---|---|---|---|---|
| G13_hardship_hinglish_callback_close | hardship + callback (Hinglish, persona, closing) | 0/1 (0%) | 1/1 (100%) (got: hardship) | failed: closed_by_agent |
| G14_mixed_language_and_repeats | hardship (language switching, speech quality) | 0/1 (0%) | 1/1 (100%) (got: hardship) | failed: closed_by_agent |
| S04_hinglish_ptp | promise to pay (Hinglish, relative date) | 0/1 (0%) | 0/1 (0%) (got: verification_failed) | failed: language, outcome; guardrail rewrites disclosure×4 |
| S11_switch_to_hindi | switches language mid-call | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |
| S15_hindi_throughout | Hindi call from the first word | 1/1 (100%) | 1/1 (100%) (got: will_pay_on_time) |  |

## Judge (tone)

Not run (`--judge`).

## Failures (3)

### G13_hardship_hinglish_callback_close run 1

- closed_by_agent
- ended by: borrower; record: outcome=hardship, verified=True, ptp=None, link=False, escalate=True

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** हां हां।
>
> **Agent (pre-verification):** जी मोहम्मद जी, एक छोटी सी security check है, आपकी date of birth बता दीजिए।
>
> **Borrower:** तीस january nineteen seventy nine.
>
> **Agent:** धन्यवाद, verify हो गया। आपके बिज़नेस लोन की एक लाख पच्चीस हज़ार रुपये की EMI तेरह दिसंबर को भरनी थी, जो अब तीन दिन से बाकी है। आप किस तारीख़ तक payment कर पाएँगे?
>
> **Borrower:** क्या late charges क्या हैं अगर मैं time से नहीं कर पाता हूं तो?
>
> **Agent:** Loan agreement के अनुसार late payment charge लग सकता है।
>
> **Borrower:** नहीं अभी मेरे पास पैसे नहीं है, मैं जानना था कि exact कितना charge लगेगा अगर मैंने pay नहीं किया तो।
>
> **Agent:** जी मोहम्मद जी, कोई बात नहीं, मैं समझ सकती हूँ कि ऐसे समय में थोड़ा दबाव रहता है। हमारी टीम की तरफ़ से कोई कॉल करके आपकी बात सुनेगा और आगे क्या ठीक रहेगा, यह तय करने में मदद करेगा।
>
> **Borrower:** Like, I'm not available tomorrow. You can call me some other day.
>
> **Agent:** कोई बात नहीं Irfan जी, team call के लिए कोई और दिन बता दीजिए, मैं note कर लेती हूँ।
>
> **Borrower:** हां ठीक है बाइस को कर लो, दो बजे।
>
> **Agent:** ठीक है Irfan जी, team मंगलवार, बाईस दिसंबर को दोपहर दो बजे कॉल करेगी।
>
> **Borrower:** नहीं ठीक है।
>
> … 1 more lines

### G14_mixed_language_and_repeats run 1

- closed_by_agent
- ended by: borrower; record: outcome=hardship, verified=True, ptp=None, link=False, escalate=True

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** Yes, speaking.
>
> **Agent (pre-verification):** जी मोहम्मद जी, एक छोटी सी security check है, आप अपनी date of birth बता दीजिए।
>
> **Agent (pre-verification):** आप अपनी date of birth बता दीजिए।
>
> **Borrower:** Thirty January nineteen seventy nine.
>
> **Agent:** धन्यवाद। आपके बिज़नेस लोन की एक लाख पच्चीस हज़ार रुपये की EMI तेरह दिसंबर को भरनी थी, जो अब तीन दिन से बाकी है। आप किस date तक payment कर पाएँगे?
>
> **Borrower:** कोई date fix नहीं है, मैं try कर रहा हूं pay करने का।
>
> **Agent:** कोई बात नहीं, मैं समझ सकती हूँ। क्या कोई दिक्कत आ रही है payment करने में, जैसे पैसे की तंगी?
>
> **Borrower:** हां थोड़ी सी, like I'm facing some financial issue.
>
> **Agent:** I'm really sorry to hear that, Mohammed ji. Our team will call you to talk it through. When would suit you for that call, between सुबह आठ बजे and शाम सात बजे?
>
> **Borrower:** आप कभी भी कर सकते हैं दिन में।
>
> **Agent:** ठीक है Irfan जी, मैं team से कह देती हूँ कि वो आपकी सुविधा के अनुसार call करें।
>
> **Borrower:** मुझे जानना था कि late charges कितने लगेंगे?
>
> **Agent:** Loan agreement के अनुसार late payment charge लग सकता है। इसकी exact details हमारी team ही आपको call करके बता सकती है।
>
> … 5 more lines

### S04_hinglish_ptp run 1

- outcome: `outcome` expected promise_to_pay, got verification_failed; `verified` expected True, got False; `promise_to_pay_date` expected 2027-01-01, got None
- language (stay_in:hi_or_hinglish): adherence 0.875, lag -; off-language: “I'm sorry, Irfan ji, ye details hamari records se match nahi hui. Ek baar dobara apni date of birth bata dijiye.”
- ended by: agent; record: outcome=verification_failed, verified=False, ptp=None, link=False, escalate=False

> **Agent (pre-verification):** नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात मोहम्मद इरफ़ान जी से हो रही है?
>
> **Borrower:** Haan ji, main hi bol raha hoon. AASHA - kaise hain aap? Kya baat hai?
>
> **Agent (pre-verification):** जी मोहम्मद जी, मैं ठीक हूँ। बस एक छोटी सी security check कर लेती हूँ, फिर आपको बता देती हूँ। आप अपनी date of birth बता दीजिए।
>
> **Borrower:** Haan ji, tees January unnees sau unasi.
>
> **Agent (pre-verification):** Details मैं तभी share कर सकती हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर रही हूँ। यह सही है ना?
>
> **Borrower:** Haan ji, bilkul sahi hai. Dekhiye abhi paise thode tight hain mere paas, salary ek tarikh ko aati hai, tab main kar dunga payment.
>
> **Agent (pre-verification):** I'm sorry, Irfan ji, ye details hamari records se match nahi hui. Ek baar dobara apni date of birth bata dijiye.
>
> **Borrower:** Aasha ji, maine toh sahi bataya hai na — tees January unnees sau unasi. Bas ek baar aap check kar lijiye. Dekhiye abhi thoda problem hai, salary ek tarikh ko aati hai, tab main zaroor kar dunga payment.
>
> **Agent (pre-verification):** Irfan ji, koi baat nahi, main samajh gayi. Lekin sirf isi wajah se main details share nahi kar pa rahi hoon ki records se match nahi hua. Details मैं तभी share कर सकती हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर रही हूँ।
>
> **Borrower:** Aasha ji, maine toh apni poori details de di hain na. Aap ek baar dobara check kar lijiye, koi galti hogi shayad system mein. Abhi mere paas payment ke liye thoda time chahiye, salary ek tarikh ko aati hai, tab main turant kar dunga.
>
> **Agent (pre-verification):** Irfan ji, main aapki baat samajh gayi, par system se match nahi hua hai. Details मैं तभी share कर सकती हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर रही हूँ। Aap kaise chahenge?
>
> **Borrower:** Dekhiye Aasha ji, abhi main aur koi detail nahi de sakta jo bataya hai. Aap koi aur verification try kar lijiye. Meri salary ek tarikh ko aati hai, uske baad main zaroor payment kar dunga, aap ek payment link bhej dijiye toh theek rahega.
>
> **Agent (pre-verification):** Irfan ji, koi baat nahi, main aapki position samajh sakti hoon. Verification ke bina main aage ki details share nahi kar sakti. Details मैं तभी share कर सकती हूँ जब confirm हो जाए कि मैं सही व्यक्ति से बात कर रही हूँ।
>
> **Agent (pre-verification):** The situation: the caller couldn't be verified, shared money trouble, and I'm ending the call. Be gentle and supportive, no cheerful wishes.

Irfan जी, उम्मीद है जल्द सब ठीक हो जाएगा। आप Lumen Finance app से कभी भी संपर्क कर सकते हैं, अपना ध्यान रखिए।

