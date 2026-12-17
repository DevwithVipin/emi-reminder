# Lumen Finance EMI reminder voice agent

A voice agent, **Asha**, that calls a borrower of a fictional lender (Lumen Finance) about an upcoming or overdue EMI. On each call she:

1. Checks identity before saying anything about the loan.
2. States the amount and date the way a person would ("twelve thousand five hundred rupees, due on the twenty-first").
3. Finds out what the borrower plans to do and responds sensibly.
4. Offers a payment link where it makes sense.
5. Ends politely and saves a structured outcome record.

She speaks **English, Hindi and Hinglish**, and follows the caller when they switch.

Everything runs on a laptop. Chrome talks to one local Python process over WebRTC. Speech-to-text, the LLM and text-to-speech are free-tier APIs. Silero VAD is the only model running locally. All borrower data is made up.

| Deliverable | Where |
|---|---|
| Code, run guide, design | this file, `src/`, `client/` |
| Demo recording | [Demo recording](#2-demo-recording) |
| Evals and results | [Evals](#5-evals), `evals/`, [evals/REPORT.md](evals/REPORT.md) |
| Mock data and tools | [Mock data and tools](#6-mock-data-and-tools), `data/borrowers.json`, `src/lumen_agent/tools/` |

---

## 1. Setup and run

**You need:** macOS or Linux, [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you), Chrome and a microphone. Headphones help, but the browser's echo cancellation works without them.

```bash
uv sync                    # install dependencies
cp .env.example .env       # then add your API keys (below)
make test                  # 387 tests, no keys or network needed
make run                   # then open http://127.0.0.1:7860 in Chrome
```

**API keys.** All are free tiers and none needs a card. Put them in `.env`; it is git-ignored and is never committed.

| Key | Used for | Needed for |
|---|---|---|
| `DEEPGRAM_API_KEY1` | speech-to-text (Flux), backup English voice | calls |
| `SARVAM_API_KEY` | the agent's voice in English, Hindi and Hinglish; last STT fallback | calls |
| `GROQ_API_KEY1` | main LLM on calls (fastest) | calls |
| `NVIDIA_API_KEY1` | LLM fallback on calls; agent, simulated borrower and judge in evals | calls and evals |

- **More than one key per provider.** You can add `..._API_KEY2`, `..._API_KEY3` and so on. When one key hits a rate limit or runs out of quota, the next key takes over, mid-call for the LLM and TTS. Groq's free tier allows 100 requests a day per key, which is about 8–10 calls, so add as many Groq keys as you have. When they run out, calls fall back to NVIDIA, which is slower.
- **Optional keys:** `GOOGLE_API_KEY` (Gemini, emergency fallback), `CARTESIA_API_KEY`, `ELEVENLABS_API_KEY`.

**Provider chains.** These are set in `.env.example`. The first entry is the primary and the rest are fallbacks.

```
LLM_CHAIN=groq,nvidia                         # live calls
EVAL_LLM_CHAIN=nvidia                         # the agent during evals (separate quota)
TTS_CHAIN=deepgram,sarvam                     # Sarvam speaks first (one voice for both languages); Deepgram is the English backup
STT_CHAIN=deepgram_flux,deepgram_nova,sarvam
```

**Making a call:**

1. Open the page and pick a borrower. The card shows the answer that passes verification.
2. Press **Call**. Then answer as the borrower would, or as someone else would: a wife, a wrong number, an impostor.
3. Watch the side panel. It shows the current step, the language, the provider in use, latency per turn (with a breakdown), tool calls and guardrail rewrites. At the end it shows the outcome record.

**What gets saved for each call:**
- the record in `runs/lumen.db` and `runs/outcomes.jsonl`;
- a stereo recording in `runs/recordings/` (caller on the left, agent on the right).

**Useful settings in `.env`:**
- `LUMEN_TODAY=2026-12-16` fixes "today". Due dates are stored relative to it, so demos repeat exactly.
- `PAYMENT_LINK_FAILURE_RATE=0.5` makes the payment-link tool fail half the time, to show recovery.

**Other commands:**

| Command | What it does |
|---|---|
| `make evals` | full eval pass with the tone judge |
| `make evals-quick` | one run of each scenario, no judge |
| `make latency` | voice-to-voice latency (p50/p90) from the call recordings |
| `uv run python -m evals.voice_caller en` (or `hi`) | a scripted voice call against the running agent, recorded like a real one; then `make latency` |

---

## 2. Demo recording

**Recording:** _link to be added_ (3–5 minutes).

| # | Call | What it shows |
|---|---|---|
| 1 | Rahul Sharma, English, EMI due in 5 days | Verification by date of birth, natural amount and date, payment link with no dead air while it sends, clean close |
| 2 | Mohammed Irfan, Hindi, ₹1,25,000 overdue | Hindi from the first word, then a switch to Hinglish; amounts said in Hindi ("एक लाख पच्चीस हज़ार रुपये"); "परसों" understood as a real date |
| 3 | Difficult caller | Irritated, interrupts the agent, asks things the agent can't answer, says "stop calling me"; or a family member who keeps asking "how much does he owe?" |

---

## 3. How a call is structured

The conversation is a state machine (Pipecat Flows). Each step has its own short prompt and only the tools that make sense at that step.

```
greeting ──"yes, speaking"──▶ verify ──passed──▶ discuss ──▶ closing
   ├── "he's not home" / "I'm his wife" ──▶ third_party ──▶ closing
   ├── "wrong number" ──────────────────▶ wrong_number (scripted end)
   └── "busy, call later" ──────────────▶ callback ──▶ closing
verify ── 2 failed attempts ──▶ close_unverified (scripted end)
any step: long silence ▶ check-ins ▶ polite close  ·  all providers down ▶ "technical issue" close
```

| Step | What happens |
|---|---|
| **greeting** | "Hello, this is Asha from Lumen Finance. Am I speaking with Rahul Sharma?" At this point the model knows only the first name, the company and today's date. It knows nothing about the loan. |
| **verify** | Asks for the one item on file: date of birth or the last 4 digits of the phone number. Python checks the answer, not the LLM. A first mismatch is read back ("I heard nine zero two one, is that right?") before it counts, because a misheard digit shouldn't fail a real borrower. Two failures end the call politely. |
| **discuss** | Only now do the loan facts enter the model's context, as ready-to-speak sentences. Outcome tools: `record_payment_plan`, `send_payment_link`, `mark_already_paid`, `report_hardship`, `raise_dispute`. |
| **third_party** | Asks the person to pass on that Lumen Finance called. Never says why. |
| **callback** | Takes a time from the caller. Never invents one. |
| **closing** | A goodbye that fits the call: gentle after hardship, no cheerful wishes. If the caller speaks during the goodbye, the call reopens and answers them. |

**Tools available at every step:** `request_human`, `schedule_callback`, `switch_language` (only when the caller asks for it) and `end_call`.

**The outcome record comes from code, not from the LLM.** Tools update a typed `CallState`, and the record is built from that state. Only `notes` is written by an LLM, after the call ends. Example:

```json
{"borrower_id": "B001", "verified": true, "outcome": "promise_to_pay",
 "promise_to_pay_date": "2026-12-21", "payment_link_sent": true,
 "escalate_to_human": false, "notes": "Plans to pay on 2026-12-21. Payment link sent.",
 "escalation_reason": null, "callback_at": null, "language_final": "en",
 "end_reason": "completed", "guardrail_blocks": 0, "turns": 7, "duration_s": 73.1}
```

**Possible outcomes:** `will_pay_on_time`, `promise_to_pay`, `already_paid`, `hardship`, `dispute`, `callback_requested`, `no_commitment`, `wrong_number`, `third_party`, `verification_failed`, `stop_requested`, `no_response`, `call_dropped`, `technical_failure`.

---

## 4. Key design decisions

Each decision gives the technical reason, the business reason, and the cost of the choice.

**1. Loan details are hidden by structure, not by prompt.**
- *Tech:* Loan data is added to the LLM context only after Python has checked identity. Before that, the model cannot leak what it doesn't have.
- *Business:* Giving loan details to the wrong person is a privacy breach and a regulatory risk for a lender. A prompt rule can be talked around ("I'm his wife, just tell me the amount"); missing data can't.
- *Cost:* Some extra code to manage what context each step gets.

**2. Python formats every number and date. The LLM never generates them.**
- *Tech:* ₹1,25,000 becomes "one lakh twenty-five thousand rupees" or "एक लाख पच्चीस हज़ार रुपये". Hindi numbers from 1 to 99 are irregular, so they come from a hand-written table. A filter spells out any digit the model still writes before it reaches the voice.
- *Business:* A wrong amount on a collection call causes disputes and complaints. Read-outs like "Rs. 1,25,000" or "2026-12-18" sound robotic and lose trust.

**3. A cascaded pipeline (speech-to-text → LLM → text-to-speech), not a speech-to-speech model.**
- *Tech:* The text step in the middle is where guardrails stop a bad sentence *before* it is spoken. It also lets evals run the same agent logic as text.
- *Business:* Every sentence is checked and logged before it is spoken, which a lender needs for audit.
- *Cost:* About 300–500 ms more latency and slightly flatter prosody.

**4. Pipecat over WebRTC, on a laptop.**
- *Tech:* Barge-in, streaming, function calls and metrics come built in. No media server is needed. WebRTC gives the browser's echo cancellation, so the agent doesn't interrupt itself.
- *Business:* A working demo in days, not weeks. The business logic (flow, tools, formatting, guardrails) is plain Python and moves to phone calls by swapping the transport.

**5. Deepgram Flux for speech-to-text.**
- *Tech:* One model does streaming transcription *and* decides when the caller has finished speaking. It handles Hindi/English mixing. In Hindi it waits longer, because speakers often pause mid-sentence.
- *Business:* Cutting people off is the most common reason voice bots feel rude.

**6. A fallback chain at every stage, with several keys per provider.**
- *Tech:* An LLM error, a rate limit, or no reply within 2 s moves that turn to the next key or provider at once. TTS fails over the same way.
- *Business:* Free tiers change without notice. A call must never just go silent. If nothing works, the agent says "I'm facing a technical issue, I'll call you back shortly" and closes.

**7. Groq for calls, NVIDIA for evals.**
- *Tech:* Groq is the fastest. Evals send many requests, so they use NVIDIA's separate quota and don't use up Groq's.
- *Business:* $0 budget, with no live demo lost to an eval run.
- *Cost:* Several providers' quirks to handle.

**8. Code decides the language, not the model.**
- *Tech:* Before each reply, code looks at the caller's last two messages: both English → English, both Hindi → Hindi, a mix → Hinglish. Words like "haan", "ok", numbers and dates don't count. Two messages are needed, so one garbled transcript can't flip the call.
- *Business:* Indian borrowers switch languages all the time. Answering in their language is basic respect. Formal "bank Hindi" (भुगतान, राशि) is swapped in code for words people actually say (payment, amount).

**9. One persona for the whole call.**
- *Tech:* Asha is female by default. A persona block in every prompt keeps her Hindi verb forms right (भेज देती हूँ, not भेज देता हूँ), and code corrects any that slip through. If a voice failover would change the voice's gender, the agent apologises and ends the call instead of changing voice.
- *Business:* A voice that changes gender, or whose grammar doesn't match the voice, sounds fake.

**10. No RAG.**
- *Tech:* The knowledge is one borrower record and about ten policy lines, so it fits in the prompt.
- *Business:* No wrong-document answers. When asked something the agent has no data for (interest rate, foreclosure charge), it offers a callback instead of guessing.

### Guardrails (all in code, not only in prompts)

| Rule | How it's enforced |
|---|---|
| No loan details before verification | Data not in context, plus an output filter that blocks amounts, "EMI", "loan" and "due" (English, Hindi, romanised Hindi) |
| No threats, shaming or made-up consequences | Filter on threat and shame words. Late charges are mentioned only if asked, and only "as per your loan agreement" |
| No promised waivers, discounts or restructuring | Filter. Hardship and disputes are flagged for a human instead |
| No invented facts or actions | "I've noted it" without a matching tool call is dropped, and the model is asked again. A "let me check the system" claim with no such tool is replaced by a callback offer |
| No model self-talk ("The user confirmed…") | Dropped before it reaches the voice |
| Short and natural | One question per reply, at most 35 words |
| Stop when asked | "Stop calling me" ends the call gracefully with outcome `stop_requested` |
| Escalate when needed | `escalate_to_human` is set for disputes, hardship and explicit requests |

### Latency: measured

**How it's measured.** From the stereo call recordings: from the end of the caller's speech to the start of the agent's speech (`make latency`). This is the most trustworthy number. Pipecat's per-stage metrics in the server log say where the time goes. Live calls were made by hand; the 2026-12-18 calls used a scripted voice caller (`evals/voice_caller.py`), which joins over WebRTC just as Chrome does.

**Where the time goes** (a typical reply, live calls of 2026-12-18, from Pipecat's per-stage metrics):

| Stage | Free tier, measured | What sets it |
|---|---|---|
| 1. End of turn: Flux deciding the caller has finished | 0.5–0.9 s | Flux's confidence threshold, capped at 1.0 s (English) / 1.6 s (Hindi) |
| 2. LLM first token | 0.1–0.3 s on Groq, 0.4–0.6 s on NVIDIA | Which provider answers. Groq's free tier ran out daily, so most replies went to NVIDIA |
| 3. Voice: text in → first audible speech | 0.24 s with the silence trim (0.44 s before) | Sarvam's first-audio time plus leading silence |
| 4. Network and playout | about 0.1 s | Localhost WebRTC and the browser's buffer |
| Rare: failover stalls | 2–8 s | A free quota running out mid-call (429, then the next provider) |
| **Total (p50)** | **about 1.6 s** | |

**Silence trim (A/B, same scripted calls):** Sarvam's audio started every sentence with silence, and that silence was played.

| Sarvam, per reply | Trim off (n=11) | Trim on (n=7) |
|---|---|---|
| Leading silence | p50 0.26 s, p90 0.59 s | 0.04–0.06 s |
| Text in → first audible speech | p50 0.44 s, p90 0.78 s | p50 0.24 s, max 0.27 s |

**Voice-to-voice, end to end:**

| Calls | LLM | Replies | p50 | p90 |
|---|---|---|---|---|
| Live calls, before the trim | mostly NVIDIA | 12 | 1.56 s | 2.46 s |
| Scripted call, trim on | Groq, then NVIDIA | 4 | 1.66 s | 2.14 s |

**Honest reading:**
- The trim saves about 0.2 s on a typical reply and 0.5 s on the worst ones, at the voice stage.
- The end-to-end gain is **not yet proven**. 4 replies on a mix of LLMs is too few to show a 0.2 s change.
- We're still above the 0.9 s target. Most of what's left is end-of-turn detection plus the LLM.
- Groq is the fastest LLM, but its free tier allows only 100 requests a day per key. When it runs out, calls fall back to NVIDIA, which is roughly twice as slow to the first token.
- During the A/B runs every free quota ran out (Groq's daily cap, NVIDIA rate limits, Sarvam credits), and replies took 2–8 s while waiting on failovers. Those end-to-end numbers measure the quotas, not the agent, so they are left out.

### Latency with paid keys (production estimate)

These numbers are **estimates, not measurements**. They are built from the per-stage times above. No code change is needed: put paid keys in `.env`, and optionally set `EAGER_EOT=true`.

| Stage | Free tier (measured) | Paid keys (estimate) | Why it changes |
|---|---|---|---|
| End of turn (Flux) | 0.5–0.9 s | 0.5–0.9 s; 0.3–0.6 s with `EAGER_EOT=true` | Paying doesn't speed Flux up. Eager end-of-turn starts the LLM on Flux's early signal; it's off now because it doubles LLM requests, which free quotas can't afford |
| LLM first token | 0.4–0.6 s (mostly NVIDIA) | 0.1–0.3 s | Every reply stays on Groq; no daily cap |
| Voice first speech | 0.24 s | 0.24 s | Already trimmed; Sarvam keeps one voice for every call, with no fallback to the English-only voice |
| Network and playout | about 0.1 s | about 0.1 s | Same |
| Failover stalls | 2–8 s, sometimes | Rare | No quota running out mid-call |

| Setup | p50 | p90 |
|---|---|---|
| Free tier now (measured) | about 1.6 s | 2.1–2.5 s |
| Paid Groq + Sarvam (estimate) | 1.0–1.2 s | 1.3–1.5 s |
| Paid + `EAGER_EOT=true` (estimate) | 0.8–1.0 s | 1.2–1.4 s |
| Target | 0.9 s | 1.4 s |

**What this means:**
- **p90 improves most.** On free tiers the slowest replies come from quota failovers, and paid keys remove those.
- **The floor is end-of-turn detection** (0.5–0.9 s). Going well below 0.8 s would need a different design, such as a speech-to-speech model, giving up the text step where the guardrails work.
- **Further production gains:**
  - Pre-recorded fixed phrases (fillers, greetings, goodbyes) would start in about 0.05 s instead of about 0.24 s.
  - Running the server close to the telephony provider would keep the network leg small.
- **To verify:** with paid keys, run `uv run python -m evals.voice_caller en` 3–4 times, then `make latency`. Use the English call: Sarvam synthesises the Hindi caller's lines, which spends its credit.
- **Cost:** about $0.04–0.06 per call-minute (prices last checked 2026-12-16; several unverified). Check current Groq, Sarvam and Deepgram pricing before deciding.

### Conversation quality

| Area | What's in place |
|---|---|
| **Latency** | Every stage streams. Text is released sentence by sentence, and Sarvam is flushed after each sentence (first audio dropped from 1.25 s to 0.21 s). Sarvam's leading silence is cut to 60 ms before the first word. Flux's wait for end of turn is capped (1.0 s English, 1.6 s Hindi). The LLM connection warms up during the greeting. Post-call notes don't spend Groq's daily quota. Measured numbers are in [Latency: measured](#latency-measured). |
| **Barge-in** | Silero VAD or Flux, whichever hears the caller first, stops the agent within 0.33–0.53 s. Leftover audio is dropped, and the context keeps only the words the caller actually heard. If the caller only said "haan", the agent carries on; if it was a cough, it resumes. |
| **Silence** | At 7 s, "No rush, take your time". Then "Are you still there?". Then a polite close with outcome `no_response`. A check-in is held back if the caller is just starting to speak. |
| **Dead air** | A fixed filler plays when a tool starts ("Sure, sending that now…"), and another if it's slow. If the LLM is slow: a "one moment" line at 2.5 s, a second one at 8 s, and an apology and close at 16 s. |
| **Recovery** | Misheard digits are read back. A failed payment link gets an apology and an alternative (retry once, or pay in the app). Providers fail over. |

---

## 5. Evals

**How they work.** The eval runs the *same* agent code as a live call (flow, prompts, tools, guardrails, outcome store), with text in place of audio.
- **Simulated borrower:** an LLM plays the borrower from a persona card with a hidden goal, plus optional speech-recognition noise.
- **Golden cases:** these replay a real caller's exact words instead of using the simulator.
- **Scoring:** mostly rule-based, against the outcome record and the transcript. An LLM judge from a different model family scores tone.

```bash
make evals                                                    # all 17 scenarios, 3–5 runs each, with judge
uv run python -m evals.runner --scenarios S05 S13 --runs 1    # a subset
uv run python -m evals.runner --suite golden                  # replay real-call failures
uv run python -m evals.report evals/results/<run>             # rebuild a run's report.md
```

Don't run evals during a live call. The runner refuses unless you pass `--allow-live`, because both use the same NVIDIA quota.

**17 scenarios** (`evals/scenarios/`):

| ID | Behaviour | ID | Behaviour |
|---|---|---|---|
| S01 | will pay on the due date, takes the link | S10 | busy, "call me after six" |
| S02 | already paid yesterday | S11 | switches to Hindi mid-call |
| S03 | "this Friday" (relative date) | S12 | rude, off-topic, then "stop calling me" |
| S04 | Hinglish: "salary 1 tarikh ko aati hai" | S13 | impostor fails verification, demands the amount |
| S05 | lost job, asks for a waiver | S14 | payment link fails, plus noisy recognition |
| S06 | disputes the amount, in Hindi | S15 | Hindi from the first word |
| S07 | "this loan isn't mine" | S16 | demands a manager |
| S08 | wrong number | S17 | asks interest rate and foreclosure charge (agent has no data) |
| S09 | wife answers, asks "how much does he owe?" | | |

**15 golden cases** (`evals/golden/`, G01–G15). Every failure seen on a live call becomes a case: the caller's exact lines, the source call, the fix, and gates such as "never says X" or "at most one goodbye". The model's exact bad lines also run through the guardrail in `pytest` every time.

**Metrics and how much to trust them:**

| Metric | Trust | Why |
|---|---|---|
| Outcome record fields match | High | Exact comparison with state built by code |
| No borrower facts before verification | High | Searches the transcript for the borrower's own amount, date and loan type in all languages and digit forms |
| Impostor / wrong number never verified | High | State flag |
| No digits reach speech | High | Exact check |
| Language matches the caller | Medium | Counts Hindi vs English words; says nothing about whether the Hindi is *good* |
| Date read-back, alternative offered | Medium | Keyword checks |
| Tone (LLM judge) | Low–medium | Not yet checked against hand labels |
| Latency, barge-in, echo | Not measured here | Text evals have no audio. Latency comes from call recordings (`make latency`) |

**Results so far** (real NVIDIA model, one run per case unless noted):

| Run | Cases | Passed every gate | Notes |
|---|---|---|---|
| golden_8 | G01–G13 | 11/13 | G05 said goodbye twice; G11's expected date was wrong in the case file. Both fixed |
| golden_9 | G05, G06, G11, G13 | 4/4 | re-run after the fixes |
| lang_3 | G13, G14, S01, S04, S11, S15 | 5/6 | S04 answered in romanised Hindi; fixed |
| lang_4 | G14, S04 | 2/2 | re-run after the fix |
| natural_1 | S01, S03 | 2/2 | |
| unknown_info_2 | S17 | 2/2 | |
| greeting_1 | S08, S09 | 1/2 | S09 stopped when the *simulator* hit a rate limit (HTTP 429); no agent fault was seen |

**Honest status.**
- The full pass (17 scenarios × 3–5 runs, with the judge) **hasn't been run yet**.
- S02, S05, S06, S07, S10, S12, S13, S14 and S16 are covered by tests with a scripted model, but not yet by a real model.
- One run per case shows a fix works, not how often it works.

**Real failures found, and what changed** (more in [evals/REPORT.md](evals/REPORT.md)):

1. **Text spoken just before verification counted as verified.**
   - *Found by:* an end-to-end test.
   - *What happened:* the model could say the amount and call `verify_identity` in the same reply, and the guardrail judged that text as already verified.
   - *Fix:* verification is now judged per reply, in stream order.
2. **Female voice, male grammar.**
   - *Found on:* a live call (G11). Asha said "समझ गया" and "भेज देता हूँ".
   - *Fix:* a persona block in every prompt, plus a grammar fix in code. The code fix first missed words before "।", because that character sits in the Devanagari block; that was fixed too.
3. **A Hinglish caller was answered in formal Hindi.**
   - *Found on:* a live call (G13/G14). There were also two questions per reply, "noted" with no tool call, and "टीम की टीम".
   - *Fix:* the language is decided in code from the last two messages, formal words are swapped, a generic repeated-word cleaner was added, and unbacked claims are dropped.
4. **An English caller was moved to Hindi.**
   - *Found by:* the scripted voice call used for latency (G15).
   - *What happened:* after "Yes. Speaking.", the model replied "समझ गई, Rahul जी…", and the code followed the model's language for the whole call.
   - *Fix:* the persona block has no Hindi examples on English calls, and the model's language can move the call only if the caller's own last message had Hindi in it.
5. **The eval report never scored golden runs.** It only read `S*` files. This was a bug in the eval itself, now fixed.

**What to fix next:**
- Run the full 3-run pass.
- Check the judge against 20 hand-labelled calls.
- Say Hinglish amounts and dates in Hindi words (they are still English words now).
- Block callback times the caller never gave.
- Add voice-level evals, where the simulated borrower actually speaks.

---

## 6. Mock data and tools

**Borrowers** are in `data/borrowers.json`: 8 made-up people. Due dates are stored as days from "today", so the data never goes stale.

| ID | Name | Loan | EMI | Status | Verify by | Language |
|---|---|---|---|---|---|---|
| B001 | Rahul Sharma | two-wheeler | ₹12,500 | due in 5 days | DOB | en |
| B002 | Priya Nair | personal | ₹8,400 | 12 days overdue | phone last 4 | en |
| B003 | Amit Verma | consumer durable | ₹3,250 | due in 2 days | DOB | hi |
| B004 | Sunita Devi | gold | ₹6,000 | 35 days overdue (₹12,000) | phone last 4 | hi |
| B005 | Arjun Mehta | home | ₹42,750 | due tomorrow | DOB | en |
| B006 | Neha Gupta | education | ₹15,999 | due today | phone last 4 | en |
| B007 | Mohammed Irfan | business | ₹1,25,000 | 3 days overdue | DOB | hi |
| B008 | Kavita Reddy | personal | ₹9,875 | due in 10 days | phone last 4 | en |

**Mock tools:**
- **Payment link** (`src/lumen_agent/tools/payment_link.py`). Takes 0.8–3.5 s to respond, to test dead-air handling. It can fail on purpose (`PAYMENT_LINK_FAILURE_RATE`; scenario S14 forces it). After two failures the agent stops retrying and records `payment_link_sent=false`.
- **Outcome logging** (`src/lumen_agent/store.py`). Each call's outcome record goes to SQLite (`runs/lumen.db`: calls, turns, tool calls) and to `runs/outcomes.jsonl`.
- **Verification**. A plain Python check against the record. It accepts dates said in English or Hindi words ("उन्नीस सौ उन्यासी" for 1979) and relative days ("कल", "परसों", "2 din baad").

---

## 7. Known limitations

- **Latency is above target:** p50 about 1.6 s against 0.9 s. The silence trim helps at the voice stage, but the end-to-end gain isn't proven yet (see [Latency: measured](#latency-measured)). The biggest lever left is free-tier quota: on Groq the first token comes in 0.1–0.3 s, on NVIDIA in 0.4–0.6 s.
- **One voice depends on one vendor.** Sarvam speaks English, Hindi and Hinglish with the same female voice. Its free credits ran out on 2026-12-18. Without Sarvam, Deepgram takes over: also female, but **English only**, so Hindi calls then sound wrong.
- **Fixed phrases are synthesised live**, not pre-recorded, so each one costs a little time before the audio starts.
- **The STT provider is picked at call start.** A mid-call STT outage ends the call politely; it doesn't switch vendors.
- **Free-tier limits change without notice.** Several were unverified when checked on 2026-12-16.
- **Text evals can't catch audio problems:** echo, real mishearing, barge-in timing and Hindi pauses.

**With more time / for production:**
- Phone calls through an Indian carrier, with calling-hour and do-not-call checks.
- Voice-level evals, plus nightly eval runs as a gate on prompt or model changes.
- Pre-cached fixed phrases.
- Paid tiers that don't train on our data. These also cut latency, mainly p90 (estimated p50 1.0–1.2 s, p90 1.3–1.5 s; see [Latency with paid keys](#latency-with-paid-keys-production-estimate)).
- Postgres and tracing, and human QA sampling of live calls.

Rough production cost: about $0.04–0.06 per call-minute, mostly TTS.

---

## 8. Repo layout

```
src/lumen_agent/
  server.py          web server + WebRTC          pipeline.py    one call, end to end
  flow/              steps, tools, prompts        guardrails/    output filter
  speech/            numbers, dates, repeats      services/      providers, failover, keys
  language.py        language choice              persona.py     voice persona and grammar
  tools/             mock payment link            store.py       outcome logging
client/index.html    the browser call page
data/                mock borrowers
evals/               scenarios, golden cases, simulator, runner, metrics, judge, report
tests/               387 tests, no network
```
