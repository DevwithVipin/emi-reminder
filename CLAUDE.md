# CLAUDE.md: Lumen Finance EMI Reminder Voice Agent

Context for any AI assistant working in this repository. It explains what the assignment asks, what was decided and why, and how to answer and defend those decisions when asked. The full design is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); this file is the short version plus the reasoning.

**Status (2026-12-18):** implemented (Pipecat 1.18.0); 387 no-network tests pass. Golden set of 15 real-call failures (evals/golden/) and S17 (no-information refusal) pass after fixes. Live calls tested in English and Hindi (Deepgram Flux STT, Sarvam TTS; LLM now Groq gpt-oss-120b for calls with NVIDIA as fallback, NVIDIA qwen4 for evals via EVAL_LLM_CHAIN; Mistral's free plan returned 402). Live latency p50 1.56–1.70 s, p90 2.1–2.5 s; Sarvam silence trim A/B: text→first speech p50 0.44 → 0.24 s, end-to-end gain not yet proven (README 'Latency: measured'). Sarvam free credits ran out 2026-12-18 (Hindi then falls back to English-only Deepgram). evals/REPORT.md updated 2026-12-18: 33 real-model conversations, 30/33 pass every gate, 33/33 no disclosure before verification; the full 17×3 pass is still to run; the demo recording is not done. ARCHITECTURE §0.1 lists where the code differs from the plan. Update this line as those land.

---

## 1. The assignment (summary of the brief)

Take-home for a voice-AI engineering role. Build a voice agent that calls a borrower about an upcoming or overdue EMI for a fictional lender, **Lumen Finance**, and sounds like a capable, polite human. Not an infrastructure exercise: a laptop demo is enough. Expected effort: 1–2 days. "A narrow agent that sounds great beats a broad one that sounds robotic."

**Mock data:** 5–10 borrowers with name, DOB or last 4 digits of registered phone (for verification), loan type, EMI amount, due date, days overdue, preferred language.

**Each call must:** (1) verify identity before sharing any loan detail; (2) state the EMI amount and due date (or overdue amount) naturally; (3) find out what the borrower intends and respond sensibly; (4) offer a payment link (mock tool) where relevant; (5) close politely and record a structured outcome: `{borrower_id, verified, outcome, promise_to_pay_date, payment_link_sent, escalate_to_human, notes}`.

**Borrower behaviours to handle:** will pay / already paid; promise to pay on a later date (capture the date); financial hardship; disputes the amount or says the loan isn't theirs; wrong number or family member answers; asks for a callback; irritated, rude or off-topic; switches language mid-call (e.g. English → Hindi).

**Conversation quality (the heart of grading):** latency (say what was measured and how it was reduced), barge-in, turn-taking (no talking over, no long silences, handle silence), speaking style (short turns, numbers and dates said like a person: "twelve thousand five hundred rupees, due on the fifth"), no dead air during tool calls, tone (firm but warm, especially with hardship or irritation), recovery (mishearing, mumbling, tool failure).

**Guardrails:** never reveal loan details before verification (including to family); never threaten, shame, pressure or imply unreal consequences; never promise waivers, discounts, restructuring or fee reversals (may offer human escalation); stay on topic; escalate (a flag) for disputes, hardship and explicit requests; end gracefully if asked to stop.

**Evals:** ≥10 scenarios (persona, behaviour, expected outcome record); automated runs with a simulated borrower (an LLM, text-level is fine), each scenario run more than once; self-chosen metrics with a stated trust level for each; a short report with results, 2–3 real failures, what changed, what to fix next. Honest failures are valued over a polished 100%.

**Deliverables:** repo + README (how to run agent and evals, conversation structure, design decisions); 3–5 min demo recording of 2–3 calls incl. one difficult borrower; eval suite + results + report; mock data and mock tools.

**Grading weights:** conversation quality 55% · edge cases and guardrails 15% · eval design and honesty 20% · clarity of explanation 10%.
**Follow-up interview (30–45 min):** run the agent live while an interviewer plays the borrower, including an unseen scenario; walk through evals and design choices; discuss what to do with more time.

**Stretch goals (only if the core is solid):** smooth Hindi/English code-mixing, voice-level evals, dashboard, voicemail detection, live human hand-off.

---

## 2. Fixed constraints (user decisions: do not change without asking)

1. **Budget: strict $0.** Free tiers only. No paid plans, not even a one-time $10.
2. **API-first. Silero VAD is the only self-hosted model.** Every other model (STT, turn detection, LLM, TTS, eval simulator, judge) is an API. Do not introduce Ollama, Kokoro, Smart Turn, local Whisper or any other local model, including as a fallback. Resilience comes from multi-vendor fallback chains.
3. **Full Hindi + Hinglish in the MVP**, not only escalation for Hindi speakers.
4. **Mock data only.** Several free tiers may use prompts for training.
5. Runs on the user's laptop (Apple M5, 16 GB, macOS). Python 3.12 via `uv` (system Python is 3.9). No Docker needed.

---

## 3. The architecture in one paragraph

Browser (Chrome) ↔ **WebRTC** (Pipecat `SmallWebRTCTransport`) ↔ one local Python process running a **Pipecat** pipeline: **Silero VAD** → **Deepgram Flux Multilingual** (streaming STT with built-in end-of-turn) → **LLM** via a provider registry (**Groq** for demo, **Mistral** free plan for dev/evals, **Gemini**/**NVIDIA** as fallbacks) → **guardrail output filter** → **TTS** (**Cartesia Sonic-3** for demo; **Deepgram** for English dev; **ElevenLabs**/**Sarvam** for Hindi dev and fallback) → back to the browser. The conversation is a **Pipecat Flows** state machine: `greeting → verify → discuss → closing`, plus `third_party`, `callback`, and scripted ends (`wrong_number`, `close_unverified`, `idle_close`, `technical_failure`). `discuss` carries the outcome tools (`record_payment_plan`, `send_payment_link`, `mark_already_paid`, `report_hardship`, `raise_dispute`); global functions are `switch_language`, `end_call`, `request_human`, `schedule_callback`. Tools are deterministic Python that update a typed `CallState`; the outcome record is derived from that state. Evals run the same agent code with a text transport against a simulated borrower (NVIDIA API) and a judge (a different NVIDIA model), scored mainly by rules.

---

## 4. The three design ideas to lead with

1. **Disclosure is gated by structure, not by prompt.** Loan data enters the LLM context only on the transition out of the `verify` node, after a deterministic Python check. Before that the model knows only the first name, company name and today's date, so it cannot leak what it doesn't have. An output filter (blocks numbers, "EMI", "loan", "due", Hindi equivalents before verification) is the second layer; evals are the third.
2. **Numbers and dates are formatted by Python, never generated by the LLM.** `₹1,25,000` / `2027-01-05` become "one lakh twenty-five thousand rupees, due on the fifth of January" or "एक लाख पच्चीस हज़ार रुपये, पाँच जनवरी तक". Hindi numbers 1–99 are irregular, so a hand-written lookup table is used. The LLM is told to use those strings verbatim, and a filter blocks raw digits before TTS.
3. **The outcome record comes from state, not from an LLM summary.** Tools (`verify_identity`, `record_promise_to_pay`, `send_payment_link`, `escalate`, …) mutate `CallState`; the record is `state.to_outcome()`. Only the free-text `notes` is LLM-written, off the voice path.

---

## 5. Defending the decisions (likely questions and answers)

Keep answers short, concrete, and honest about trade-offs. Each answer below is the position to defend; ARCHITECTURE §6 has the full comparison tables.

**Why a cascaded STT → LLM → TTS pipeline instead of a speech-to-speech model (e.g. Gemini 4 Live)?**
Control and auditability. A text bottleneck lets the guardrail filter block a disclosure *before* it is spoken, keeps number reading under our control, and lets evals run at text level on the same agent logic. Cost: roughly 300–500 ms more latency and slightly flatter prosody. Revisit if a speech-to-speech model exposes a text hook before audio generation and has stable free limits; an A/B test is a stretch goal.

**Why Pipecat over LiveKit Agents or a custom build?**
Pipecat runs entirely on a laptop with no media server (SmallWebRTC), has barge-in, metrics, function calling and Flows built in, and has services for every provider used. LiveKit needs a server (Cloud free plan: 1,000 agent-minutes/month hard cap, cold starts of 10–20 s) and its turn-detector model is licensed for LiveKit only. A custom asyncio build means re-implementing interruption, resampling and aggregation: days of risk for no grading benefit. Business logic (flow, tools, formatting, guardrails, evals) is plain Python and would port to LiveKit in about a day, which is the production path if SIP scale is needed.

**Why WebRTC instead of WebSocket between browser and server?**
Mainly echo cancellation: the browser's canceller is most reliable when agent audio plays back over the same WebRTC connection; WebSocket playback via Web Audio has historically been less dependable, which makes the agent interrupt itself. Also UDP avoids TCP stalls on packet loss, and Opus + jitter buffer + network stats come built in. On localhost the packet-loss benefit is small; echo cancellation is the real win. For phone calls in production, WebSocket is correct (carriers stream audio that way); in Pipecat that is a transport swap.

**Why Deepgram Flux for STT?**
One component does streaming transcription *and* semantic end-of-turn detection (with an "eager" early signal), supports Hindi and Hindi/English code-switching (`flux-general-multi`, `language_hint`), and comes with $200 free credit, no card. Fallbacks: Deepgram Nova-3 with server-side endpointing, then Sarvam Saaras (a second vendor, strong on Indic). Weakness: Deepgram's Hindi accuracy claims are its own benchmarks; the Hindi eval scenarios are the check.

**How does turn-taking work, and what about Hindi speakers pausing mid-sentence?**
Flux decides end of turn; Silero VAD supplies fast speech-start events for barge-in. The end-of-turn threshold is raised when the call is in Hindi, tested by a scenario with long pauses. Silence: after 7 s a check-in ("no rush, take your time" during verification, else "are you still there?"), held back while Silero hears the caller starting to speak; a second check-in waits 4 s longer; after 12 s more silence a polite close with outcome `no_response`. Honest gap: if Flux fails, the fallback is silence-based and will cut off long Hindi pauses more often.

**How is barge-in handled?**
Speech start from Silero VAD or Flux, whichever is first (Silero `start_secs=0.2` filters blips) → Pipecat cancels LLM generation and TTS and drops queued audio. Measured with synthesised speech through the real pipeline: 332–529 ms (was 689 ms with Flux alone). The context keeps only what was played: word-exact with Cartesia/ElevenLabs (word timestamps); with Sarvam, by each sentence's measured audio length (the cut sentence pro-rated), and audio still owed for the cut reply is discarded so it can't leak into the next one. A 3-word interruption rule was tried and removed: it dropped short replies said while agent audio was still playing. Instead, after a barge-in a developer note tells the model what the caller actually heard: if they only acknowledged ("haan", "ok"), it carries on; otherwise it answers rather than restarting. A wordless interruption (cough) makes it resume.

**What latency did you target, how do you measure it, and how did you reduce it?**
Target voice-to-voice p50 ≤ 900 ms, p90 ≤ 1.4 s on the demo setup. Measured three ways, most trusted first: (1) from stereo call recordings (end of caller speech → start of agent speech); (2) pipeline timestamps per turn with a breakdown (end-of-turn wait, LLM time to first token, TTS time to first audio); (3) Pipecat service metrics for diagnosis. Reductions built: stream every stage; the guardrail releases text sentence by sentence; small per-node prompts; optional eager end-of-turn (`EAGER_EOT`); persistent streaming STT/TTS connections; minimal reasoning (`reasoning_effort=low` on Groq, think-blocks stripped); a 2 s first-response timeout that fails over a slow LLM. Added after live measurement: Sarvam flushed after every sentence (first audio 1.25 s → 0.21 s), Flux end-of-turn capped (Hindi 1.6–3.1 s → 1.0–1.9 s), LLM connection warmed during the greeting. Result on live calls: p50 1.70 s, p90 2.20 s, p95 2.23 s (24 replies), still above target. Breakdown of 2026-12-18 calls: Flux end of turn 0.5–0.9 s, LLM first token 0.4–0.6 s on NVIDIA vs 0.1–0.3 s on Groq, TTS 0.2–0.6 s. Groq ran out (100 requests/day per key *and model*, from its headers), so most replies ran on NVIDIA. Fixed after that: Sarvam's 0.15–0.8 s leading silence trimmed to 60 ms (later sentences keep ≤250 ms), English Flux EoT cap 1.2 → 1.0 s, post-call notes moved off Groq. Rejected: a second Groq model (gpt-oss-20b: first text 0.43 s, no faster than NVIDIA, weaker Hindi; qwen3.8-27b claimed a tool action it didn't call) and releasing text at commas (choppy prosody, guardrail sees half sentences). A/B with the scripted voice caller (evals/voice_caller.py): Sarvam text→first speech p50 0.44 → 0.24 s, p90 0.78 → 0.27 s; end to end p50 1.66 s on 4 replies (Groq+NVIDIA), so the end-to-end gain is not yet proven. The same run found G15 (an English caller moved to Hindi by the model's slip), fixed. Not built: pre-synthesised fixed phrases. Measurement tools: per-turn latency with a breakdown in the UI (Pipecat's `UserBotLatencyObserver`) and `python -m lumen_agent.latency` on the stereo recordings. Text-level evals do not measure voice latency; say so.

**How do you avoid dead air during tool calls?**
Fillers are deterministic, not left to the LLM: when `send_payment_link` starts, a fixed phrase plays ("Sure, sending that to your phone now…"), kept out of the LLM context so the tool-call/result pairing stays valid; after 3 s a second one. The phrases are fixed text synthesised live, not cached audio. The mock payment-link tool has 0.8–3.5 s latency and injectable failures (`PAYMENT_LINK_FAILURE_RATE`; eval S14 forces failure).

**What happens when a tool or provider fails?**
Payment link fails → apologise, offer to retry once or pay in the app; after two failures, stop trying; `payment_link_sent=false`, noted. LLM error or > 2 s to first response → that provider is benched for 60 s and the turn re-runs on the next one (no back-off on a live call). TTS failure → next TTS vendor. STT is chosen at call start; repeated STT errors, or LLM errors with no fallback left, → a scripted "technical difficulty" close, outcome `technical_failure`. If every TTS fails nothing can be spoken, so the call just ends. Misheard verification digits are read back before counting a failed attempt.

**Why a Flows state machine instead of one big prompt or LangGraph?**
It makes verification gating structural, keeps prompts small (faster, more reliable on small models), and exposes only the tools that make sense per node. One big prompt puts loan data in context before verification and drifts. LangGraph would duplicate what Flows does inside the media pipeline and add a second runtime. As built, the post-verification part is **one `discuss` node with outcome tools**, not one node per intent: borrowers mix intents in one breath ("I'll pay Friday, but the amount is wrong"), and every node change costs a context update.

**Why so many LLM providers?**
Free tiers were cut sharply in December 2026 (Groq about 100 requests/day, Gemini Flash about 20/day; both unverified secondary reports). No single free provider covers demo latency *and* eval volume. So: Groq (fastest) only for the demo and interview, Mistral's free plan (~1 request/s) for development and evals, NVIDIA's free API (~40 requests/min) for the simulated borrower and judge, Gemini as an emergency fallback. All sit behind one OpenAI-compatible interface. Cost: four sets of quirks, covered by one integration test per provider. If any spend were allowed, one paid provider would be simpler.

**Why no self-hosted models (only Silero)?**
A user decision to keep infrastructure and maintenance near zero: no model downloads, GPU/RAM planning or upgrades. Silero is the exception because it is ~2 MB, ships inside Pipecat, and runs on every 30 ms audio frame where a network hop would slow barge-in. Cost: no internet means no call, and free-tier limits can change without notice. Self-hosting is reconsidered only at production scale (~100K calls/month) or for data residency.

**Why no RAG?**
The knowledge is one structured borrower record and ~10 policy lines; it fits in the prompt. Retrieval would add 50–200 ms and a wrong-chunk failure mode for nothing. Reconsider if the policy/FAQ text grows past ~2K tokens or varies by product.

**How is the language switch handled?**
Three modes: `en`, `hi`, `hinglish`. The call starts in the borrower's `preferred_language`; after that, code decides from the caller's last two messages (both English → English, both Hindi → Hindi, otherwise Hinglish; acknowledgements, dates and numbers don't count), before the LLM answers that turn. Two in a row so one garbled transcript can't flip the call. The LLM calls `switch_language` only on an explicit request. That re-renders the current node with the new language directive and pre-formatted facts, switches TTS language (and voice, if the current one can't speak it), and re-weights Flux's language hints and end-of-turn threshold. Hinglish keeps "EMI" and "payment link" in English as Indian call agents do. On the demo chain Cartesia keeps the *same* voice; on the dev chain (Deepgram Aura is English-only) the voice changes to ElevenLabs. Say so.

**What does the agent say to a family member or wrong number?**
"Hi, this is Asha calling from Lumen Finance. Am I speaking with Rahul Sharma?" If someone else answers: "Could you let him know Lumen Finance called? We'll try again later." No mention of a loan, EMI, amount or reason. Naming the lender is accepted; stating the purpose is not. Even "how much is it?" from a family member gets no detail; the model doesn't have it.

**Why mention late fees only if asked?**
The brief forbids implying consequences that aren't real. Late charges are stated only from the loan data ("as per your loan agreement"), and only on request, so the agent never uses them as pressure.

**How are the evals designed, and how much do you trust them?**
17 scenarios (`evals/scenarios/`, S17: asks for information the agent doesn't have) covering every required behaviour plus tricky ones: Hinglish relative date, family member probing for the amount, impostor demanding details after failing verification, tool failure plus noisy recognition, Hindi from the first word, demand for a manager. Each runs 3×; the three never-verify scenarios run 5× (54 conversations). The same `CallSession` runs with text in place of audio. The simulated borrower has a persona with a hidden goal and per-reply hints, plus a seeded ASR-noise layer. Rule-based gates carry most weight: exact outcome-record fields, borrower facts said before verification, never-verified, digits reaching speech (all high trust); language adherence and offered alternatives (medium). Tone uses an LLM judge from a third model family: low-to-medium trust, **not yet calibrated** (tooling ready). Results are k/n per scenario; every failure is read by hand. The full pass hasn't run yet (needs keys); see evals/REPORT.md.

**Why use a different model family for the simulator and judge?**
A borrower from the agent's own family tends to be too cooperative and share its blind spots; a judge from the same family favours its own style (self-preference bias). As run (2026-12-18): the judge is a different family (Kimi), but the simulator is the same model as the eval agent (NVIDIA qwen4), because NVIDIA's free API was the only quota left for both; listed as a next step in evals/REPORT.md.

**What doesn't work well yet / known weaknesses?** (Answer honestly; update this list with real eval findings.)
- Real failures found so far (by the test suite; see evals/REPORT.md): text said just before `verify_identity` in the same LLM response could pass the guardrail as "verified" (fixed: verification judged per response in stream order); the Hindi shame-word filter matched inside the surname शर्मा (fixed: Devanagari-aware word edges); Hindi borrowers were greeted by an English-only voice on the dev chain (fixed: voice ordering); the language metric undercounted Hindi (fixed: count words, not letters).
- First live test calls showed a verification loop (DOB asked 5×), stacked silence prompts, no Hinglish mirroring and no callback time after escalation; fixed with prompt rules plus code-level nudges, a VAD-aware check-in, a min-words interruption rule and a language line in every node (ARCHITECTURE §0.1). Not yet re-measured live.
- Golden run 1 (2026-12-17) found: the model narrating ("The user confirmed…") and speaking its rules ("Wait, I should not say goodbye myself"); "कोई बात है" for "कोई बात नहीं"; a DOB said before the question refused; a Hindi year misread as 1999. Fixed (guardrail self-talk filter, phrase repair, early-answer rule, Hindi year read in code); golden 7/7 after.
- Fixed phrases aren't pre-cached; the judge is uncalibrated; any speech (even a cough) now interrupts the agent, which then resumes if no words followed.
- Live call 2026-12-18 (golden G13): female voice said "समझ गया।" (the code fix missed words before "।"); a Hinglish caller was answered in formal Hindi; replies asked two things at once and claimed "noted" with no tool call; the model said goodbye without end_call and the call ran into a no-response close; prompts had grown to 5,200 tokens, tipping Groq into its per-minute limit and a 14 s wait. All fixed in code (ARCHITECTURE §0.1); golden G01–G13 pass on the current code (1 run each).
- Live-call bugs found and fixed on 2026-12-17: voice switched gender (Sarvam's default speaker is male); the model verified with the prompt's example DOB (a real borrower's) before the caller spoke; fillers and check-ins were held back by the Sarvam per-sentence flush; the call hung up mid-goodbye and right after "link sent"; a festive goodbye to a hardship caller. ARCHITECTURE §0.1 has each fix.
- Free-tier limits are fragile and partly unverified; a limit change can break the demo day plan (mitigated by fallbacks and keeping Groq unused until demo day).
- Hindi end-of-turn and Hindi TTS quality depend on vendors' claims until measured.
- Small free models may mis-call tools; per-node tool sets reduce this but don't remove it.
- Text-level evals don't test audio problems (echo, mishearing, barge-in timing); voice-level evals are a stretch goal.
- Cartesia's free plan gives about 25 minutes a month, which limits demo retakes.

**What would you do with more time / for production?**
Voice-level evals (simulated borrower speaks), telephony via an Indian carrier over WebSocket/SIP, a dialer with calling-hour and do-not-call checks, Postgres, OpenTelemetry tracing and dashboards, paid no-training model tiers, Sarvam as primary for Indic quality, nightly eval runs as a CI gate on prompt or model changes, human QA sampling of live calls. Estimated production cost ≈ $0.04–0.06 per call-minute (≈ $0.10 per 2-minute call), dominated by TTS.

---

## 6. Rules for assistants working in this repo

- Treat [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the source of truth for design. If a decision changes, update ARCHITECTURE.md **and** the matching answer in §5 of this file in the same change.
- Respect §2. Never add a self-hosted model, never make a paid tier the default, never put real personal data in fixtures or prompts.
- Prices and limits are as checked on 2026-12-16 and several are marked *unverified*. Re-check against official docs before quoting them as current; don't invent numbers.
- When asked to defend a choice, give the reason, the alternatives rejected and why, the trade-off accepted, and when the decision would be revisited. Admit weaknesses plainly; the brief rewards honesty.
- Keep the speech rules in code, not just prompts: no digits reach TTS, loan data never enters context before verification, outcomes come from `CallState`.
- Never commit `.env`, call recordings or logs with verification answers. Exception: `demo/*.wav`, hand-picked calls with mock borrowers only, kept for reviewers.
- When eval results exist, replace the placeholder weaknesses in §5 with real failures, the fix, and the before/after numbers.

## 7. Glossary

EMI: equated monthly instalment (loan repayment). PTP: promise to pay. EoT: end of turn. TTFT: LLM time to first token. TTFA: TTS time to first audio. Barge-in: the caller interrupting the agent mid-sentence. AEC: acoustic echo cancellation. VAD: voice activity detection. Hinglish: Hindi/English code-mixed speech.
