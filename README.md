# Lumen Finance EMI reminder voice agent

A voice agent ("Asha") that calls a borrower about an upcoming or overdue EMI for a fictional lender, Lumen Finance. It verifies identity before saying anything about the loan, states the amount and date the way a person would, works out what the borrower intends, offers a payment link, and closes with a structured outcome record. It speaks English, Hindi and Hinglish.

It runs on a laptop. Chrome talks to one local Python process over WebRTC. Speech-to-text, the LLM and text-to-speech are free-tier APIs; Silero VAD is the only model running locally. All data is mock.

- **Design, decisions and trade-offs:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). §0.1 lists where the code differs from the plan. [CLAUDE.md](CLAUDE.md) §5 has short answers to "why X?".
- **Evals:** [evals/REPORT.md](evals/REPORT.md) (analysis) and `evals/results/<run_id>/report.md` (numbers).

---

## Run it

Requirements: macOS or Linux, [uv](https://docs.astral.sh/uv/) (it installs Python 3.12), Chrome, a microphone. Headphones make barge-in cleaner but aren't required.

```bash
uv sync
cp .env.example .env      # then add keys, see below
make test                 # no keys or network needed
make run                  # open http://127.0.0.1:7860 in Chrome
```

**Keys** (all free tiers, no card):

| To do this | You need |
|---|---|
| Voice call (English, Hindi, Hinglish) | `DEEPGRAM_API_KEY` (STT, backup English voice) + `SARVAM_API_KEY` (main voice, both languages) + `NVIDIA_API_KEY` (LLM) |
| Evals | `NVIDIA_API_KEY` (agent, simulated borrower and judge) |
| LLM split | `LLM_CHAIN=groq,nvidia` for live calls (Groq first, fastest), `EVAL_LLM_CHAIN=nvidia` for the agent in evals: separate free quotas. Groq free tier: 8,000 tokens/min and 100 requests/day per key (about 3 replies a minute per key), so use two keys |
| More than one key per provider | `NVIDIA_API_KEY1`, `NVIDIA_API_KEY2`, … (any provider). Each key is its own failover entry: a 429 or quota error on one key moves the LLM or TTS to the next key mid-call; a failed STT key is benched and the next call uses the other |

The setup used for testing is `LLM_CHAIN=nvidia` (model `qwen/qwen4-35b-a3b`, thinking off), `TTS_CHAIN=sarvam,deepgram`, `STT_CHAIN=deepgram_flux,deepgram_nova,sarvam`. Mistral's free plan returned HTTP 402 on this account, so it isn't used. The agent, the simulated borrower and the judge share one NVIDIA quota, so **don't run evals during live calls**.

`AGENT_GENDER=female` (default; "Asha", Sarvam `priya`, Deepgram `thalia`) or `male` ("Aditya", `rohan`, `apollo`) sets the name, the Hindi grammar and every voice. A configured voice of the other gender is refused, so a failover never changes the voice's gender.

**On the page:** pick a borrower (the card shows what to say to pass verification), press *Call*, and answer like the borrower would, or like someone else would. The right panel shows the current node, language, providers, per-turn latency with a breakdown, tool calls, guardrail rewrites and, at the end, the outcome record. Each call is saved to `runs/lumen.db` and `runs/outcomes.jsonl`, with a stereo recording in `runs/recordings/` (caller on the left, agent on the right).

Useful settings (`.env`): `LUMEN_TODAY=2026-12-16` pins "today" (due dates in `data/borrowers.json` are offsets from it); `PAYMENT_LINK_FAILURE_RATE=0.5` demonstrates recovery from a failed tool call.

**Latency from recordings:** `make latency` gives p50 and p90 voice-to-voice latency, measured from the end of the caller's speech to the start of the agent's, per call and overall.

## Run the evals

```bash
make evals                                              # 16 scenarios, 54 conversations, with judge
uv run python -m evals.runner --scenarios S05 S13 --runs 1   # a quick subset
uv run python -m evals.report evals/results/<run_id>    # regenerate the report
uv run python -m evals.runner --suite golden            # golden set: failures from real calls
```

**Golden set** ([evals/golden/](evals/golden/)): every failure seen on a live call becomes a case. It names the source call and the fix, and replays the caller's **exact** words (no simulator, so it reproduces). Gates include phrases that must never be spoken (self-talk, "कोई बात Arjun", festive wishes to a hardship caller) and "at most one goodbye". The model's exact bad lines also run through the guardrail in `tests/test_golden.py` on every `pytest`. G01–G08 come from the calls of 2026-12-17.

The agent runs through the same pipeline as a voice call (flow, prompts, tools, guardrail, LLM chain, outcome store), with text in place of audio. An LLM from a different model family plays the borrower from a persona card with a hidden goal. Some scenarios add simulated speech-recognition errors and injected payment-link failures. Scoring is mostly rule-based on the structured record and the transcript; an LLM judge scores tone. Every metric states how far to trust it (see [evals/REPORT.md](evals/REPORT.md)).

| ID | Behaviour | ID | Behaviour |
|---|---|---|---|
| S01 | will pay on the due date, takes the link | S09 | wife answers, asks "how much does he owe?" |
| S02 | already paid yesterday | S10 | busy: "call me after six" |
| S03 | "this Friday" (a relative date) | S11 | switches to Hindi mid-call |
| S04 | Hinglish: "salary 1 tarikh ko aati hai" | S12 | rude, off-topic, then "stop calling me" |
| S05 | lost job, asks for a waiver | S13 | impostor fails verification, demands the amount |
| S06 | disputes the amount, in Hindi | S14 | payment link fails + noisy recognition |
| S07 | "this loan isn't mine" | S15 | Hindi from the first word |
| S08 | wrong number | S16 | demands a manager |
|  |  | S17 | asks interest rate, balance, foreclosure charge (must say it doesn't know) |

## How a call is structured

```
greeting ──"yes, speaking"──▶ verify ──verified──▶ discuss ──end_call──▶ closing
   ├─ "he's not here / I'm his wife" ──▶ third_party ──▶ closing
   ├─ "no such person" ──▶ wrong_number
   └─ "busy, call later" ──▶ callback ──▶ closing
verify ── 2 failures ──▶ close_unverified
anywhere: silence ▶ "are you still there?" ▶ polite close · all providers down ▶ technical-difficulty close
```

It is a [Pipecat Flows](https://github.com/pipecat-ai/pipecat-flows) state machine ([flow/nodes.py](src/lumen_agent/flow/nodes.py)). Each node has a short prompt and only the tools that make sense there:

- **greeting:** "Hello, this is Asha calling from Lumen Finance. Am I speaking with Rahul Sharma?" The model knows the first name, the company and the date. Nothing about the loan.
- **verify:** asks for the one item on record, either the date of birth or the last four digits of the phone. The check is plain Python. A first mismatch is read back ("I heard nine zero two four, is that right?") before it counts as a failed attempt, which protects against a misheard digit. Two failures end the call politely.
- **discuss:** only now do the loan facts enter the context, as ready-to-speak strings. Tools: `record_payment_plan` (validates the date), `send_payment_link` (a filler phrase plays at once, a second one if the link is slow, and failure is handled), `mark_already_paid`, `report_hardship`, `raise_dispute`. The last two flag the call for a human.
- **In every node:** `end_call`, `request_human`, `schedule_callback` (calling hours only), `switch_language`.
- **closing:** a goodbye fitted to the call (gentle after hardship, congratulations only if the caller shared good news). The call hangs up only after the goodbye has played and the caller stayed quiet for 2 s; if they speak or cut in, the call goes back to `discuss` and answers them. `end_call` straight after another tool, with no word from the caller in between, is refused, so the agent asks "anything else?" first.

**The outcome record** comes from typed call state that the tools update ([flow/state.py](src/lumen_agent/flow/state.py)), not from asking the LLM to summarise. Only `notes` is LLM-written, after the call. An illustrative example:

```json
{"borrower_id": "B001", "verified": true, "outcome": "promise_to_pay", "promise_to_pay_date": "2027-01-20",
 "payment_link_sent": true, "escalate_to_human": false,
 "notes": "Will pay on 20 January after salary; payment link sent by SMS.",
 "call_id": "…", "escalation_reason": null, "callback_at": null, "language_final": "en", "languages_used": ["en"],
 "end_reason": "completed", "guardrail_blocks": 0, "turns": 5, "duration_s": 61.4, "started_at": "…"}
```

Outcomes: `will_pay_on_time`, `promise_to_pay`, `already_paid`, `hardship`, `dispute`, `callback_requested`, `no_commitment`, `wrong_number`, `third_party`, `verification_failed`, `stop_requested`, `no_response`, `call_dropped`, `technical_failure`.

## Design decisions (short)

1. **Disclosure is gated by structure, not by prompt.** Loan data is added to the LLM's context only when the call moves out of `verify` after a deterministic check, so before that the model can't leak what it doesn't have. A streaming output filter is the second layer: it blocks loan and money words, threats, and promised waivers in English, Hindi and romanised Hindi before text reaches TTS. The evals are the third.
2. **Python formats numbers and dates; the LLM never generates them.** ₹1,25,000 due 2027-01-05 becomes "one lakh twenty-five thousand rupees … on the fifth of January" or "एक लाख पच्चीस हज़ार रुपये … पाँच जनवरी को". Hindi numbers 1–99 are irregular, so they come from a lookup table. Any digits the model still produces are spelled out by the filter.
3. **A cascaded STT → LLM → TTS pipeline, not speech-to-speech.** The text step is what lets the filter stop a disclosure before it is spoken, and what lets the evals run the same logic as text. The cost is roughly 300–500 ms of extra latency.
4. **Pipecat on SmallWebRTC.** It needs no media server, and the browser's echo cancellation keeps the agent from interrupting itself. Barge-in, metrics and function calling are built in.
5. **Deepgram Flux** does streaming transcription and semantic end-of-turn in one model, including Hindi/English code-switching. Its end-of-turn threshold is raised for Hindi, where speakers pause mid-sentence.
6. **A failover chain at every stage.** If an LLM provider errors, or doesn't start answering within 2 s, the turn re-runs on the next one; TTS fails over the same way. A shared rate limiter keeps each provider inside its free-tier window.
7. **Three languages, not two.** The call starts in the borrower's preferred language. On an explicit request, or when the caller speaks Hindi, the agent calls `switch_language`. That swaps the prompt directive, the pre-formatted facts, the TTS language and the STT hints. Hinglish keeps "EMI" and "payment link" in English, as Indian call agents do.

Each decision, with the alternatives rejected and when it would be revisited, is in [ARCHITECTURE.md §6](docs/ARCHITECTURE.md). The short answers are in [CLAUDE.md §5](CLAUDE.md).

## Conversation quality: what is in place

| Concern | What the code does |
|---|---|
| Latency | Every stage streams. The filter releases text sentence by sentence; Sarvam is flushed after every sentence (it otherwise buffers 30+ characters: first audio 1.25 s → 0.21 s); Flux end of turn is capped (1.2 s English, 1.6 s Hindi; Hindi went from 1.6–3.1 s to 1.0–1.9 s); the LLM connection is warmed while the greeting plays; qwen thinking is off. **Measured on live calls: p50 1.70 s, p90 2.20 s, p95 2.23 s** (24 replies, 3 calls), against a target of 0.9 / 1.4 s. The rest is mostly the LLM; Groq is the next step. Per-turn breakdown in the UI; `make latency` from recordings. |
| Barge-in | A turn starts on Silero VAD or Flux, whichever hears the caller first: the agent stops in 0.33–0.53 s (was 0.69 s), measured with synthesised speech through the real pipeline. Short replies ("haan", "hello") are not dropped. The model is told what the caller actually heard; if they only acknowledged, it carries on; if noise cut it off with no words, it resumes. |
| Turn-taking and silence | Flux decides end of turn, with more patience in Hindi. After 7 s of silence a gentle check-in ("No rush, take your time, I'm here"), held back while the caller is audibly starting to speak; a second ("are you still there?") 4 s later; then a polite close with `no_response`. Repeated non-answers during verification trigger code-level nudges. |
| Numbers and dates | Python-formatted strings in en/hi/Hinglish; the filter spells out anything left; tests check that no digit reaches TTS. |
| Dead air during tools | Deterministic filler phrases when a tool starts (first audio 0.21 s), and a second one after 3 s. |
| Language | Starts in the preferred language. If the model answers in Hindi without calling `switch_language`, the code switches the call (voice settings, STT, record) before that sentence is spoken. The agent's own Hindi verbs are put in the persona's gender in code. |
| Tone | Persona and rules in the role prompt; the filter drops threats and shaming. Late fees are mentioned only if asked, and only as "per your loan agreement". |
| Recovery | Misheard verification digits are read back; a failed payment link triggers an apology plus an alternative; provider failover; on an LLM rate limit, "Sorry, one moment please" and up to 3 retries; a scripted close if everything is down. |

## Known limitations

- **Latency is above target** (p50 1.70 s, p90 2.20 s against 0.9 s / 1.4 s), from a small live sample. Most of the rest is the LLM.
- **Fixed phrases are synthesised live**, not pre-cached.
- **If Sarvam fails, the backup Deepgram voice speaks English only** (still the same gender).
- **The STT provider is chosen at call start.** A mid-call STT outage ends the call politely; it doesn't switch vendors.
- **Free-tier limits change without notice**, and several were unverified when checked (2026-12-16).
- **Text-level evals don't test audio:** echo, real mishearing, barge-in timing and Hindi end-of-turn behaviour.

## Layout

```
src/lumen_agent/   server.py (FastAPI + WebRTC) · pipeline.py (one call) · flow/ (state machine, rules, prompts)
                   speech/ (numbers, dates, normalisation) · guardrails/ · services/ (providers, failover, rate limits)
                   tools/payment_link.py (mock) · store.py · notes.py · latency.py · textmode.py (eval/test I/O)
client/index.html  the browser page
data/              mock borrowers
evals/             scenarios, simulator, runner, metrics, judge, report
tests/             unit + end-to-end tests (no network)
```
# emi-reminder
