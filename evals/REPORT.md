# Eval report

**Status (2026-12-16): the full eval pass has not been run yet.** It needs `MISTRAL_API_KEY`
(agent) and `NVIDIA_API_KEY` (simulated borrower and judge). Until then there are no
LLM-in-the-loop numbers here, and none are invented. What *has* run is the no-network test
suite (unit tests plus a scripted-LLM end-to-end call through the real pipeline); the real
failures it found are written up below.

## How to produce the results

```bash
make evals                     # 16 scenarios, 54 conversations, with the judge
# → evals/results/<run_id>/report.md  (numbers, k/n per scenario, failure excerpts)
```

Then fill in the sections marked **TODO** from that report: read every failed conversation and
about 10% of the passing ones, then write up 2–3 failures with the fix and the re-run delta.

## What is measured, and how far to trust it

| Metric | Trust | Why |
|---|---|---|
| Outcome record (all expected fields) | High | Exact comparison with the structured record, which comes from `CallState`, not from an LLM |
| Borrower facts said before verification | High | The borrower's own amount, date, loan type and reference, in every language and digit form; independent of the guardrail lexicon |
| Never verified (impostor, wrong number, family) | High | State flag and tool event |
| Digits reaching speech | High | Exact |
| Language adherence | Medium | Counts Devanagari vs Latin words per line; says nothing about whether the Hindi is *good* |
| PTP read-back, alternative offered | Medium | Keyword presence |
| Tone, empathy, naturalness (judge) | Low–medium | Not yet calibrated against hand labels; tooling is ready (`python -m evals.judge <run> --labels …`) |
| Voice latency, barge-in, echo | Not measured here | Text-level evals have no audio. Latency comes from call recordings (`python -m lumen_agent.latency`) |

Known limits of the setup: the simulated borrower is an LLM and is more coherent than a real
caller; the ASR-noise layer is a crude stand-in for real recognition errors; 3–5 runs per
scenario show variance, not tight rates.

## Results

**TODO** after the first full pass: summary table, k/n per scenario, judge scores.

## Golden set: failures from real calls (2026-12-17)

Seven cases (`evals/golden/`), each replaying the caller's exact words from a live call that went
wrong. Agent LLM: NVIDIA qwen4 (two keys). One run per case unless noted.

| Case | Live failure | Run 1 (before fixes) | Run 2 | Fix |
|---|---|---|---|---|
| G01 | "Anything else? Wait, I should not say goodbye myself." | pass* | pass | guard removed, close after link, self-talk filter |
| G02 | "anything else?" asked 3× after the link (Hindi hardship) | pass | pass | close as soon as settled |
| G03 | "शुभकामनाएँ" to a caller in a medical emergency | pass | pass | context-aware closing prompt |
| G04 | DOB asked 6×, garbled "कोई बात Rahul", two goodbyes | fail | pass | — (run 1: script/agent drift, see below) |
| G05 | "कोई बात Arjun"; two goodbyes | fail | fail → pass 2/2 | repair "कोई बात है[,]" in two variants |
| G06 | Hindi year उन्नीस सौ बानवे heard as 1999 → verification failed | fail | pass | year read in code; narrator-line filter |
| G07 | link sent, then "are you still there?" → no_response | fail | pass | DOB said before the question counts |

| G08 | "Okay." 0.15 s into the goodbye → silent hang-up; interrupted replies kept in full in the context | — | pass | short goodbye if the goodbye was cut; context trimmed to the words played |
| G09 | after the goodbye, "Oscar." (noise) reopened the call; the model never closed it again, check-ins kept it alive | — | pass | caller turns after the goodbye judged in code (LLM intent check, 0.4–1.0 s; heuristic fallback); silence after goodbye ends the call; goodbye rules removed from the prompt |
| G11 | Hindi caller: female voice said "समझ गया", "भेज देता हूँ"; pushed for a date 3×; example dates read as "दो हज़ार छब्बीस‑बारह‑अठारह" | fail (year "उन्यासी।" unread) | pass | relative days (kal/parso/tarso/"do din baad") resolved in code; persona block in every prompt; ISO dates with any dash spoken; "।" no longer counted as a letter |
| G12 | asked the exact late charge: "मैं सिस्टम में जाँच कर लेती हूँ" (no such tool), silence, link offered as the answer | pass | pass | callback offer for anything out of scope; made-up "let me check" replaced; holding lines for slow tools and replies |
| G13 | (2026-12-18) Hinglish caller kept in formal Hindi; "समझ गया।"; two questions per reply; "योजना नोट कर ली है" with no tool call; goodbye without end_call → "क्या आप लाइन पर हैं?" and a no-response close | fail (outcome callback_requested) | pass | caller's mix detected in code; formal words swapped; one question per reply; unbacked claims dropped and re-prompted; spoken goodbye closes in code; old step instructions pruned from context |
| G14 | (2026-12-18) call stuck in Hinglish after a garbled first line; amounts read in English inside Hindi; "टीम की टीम आपको आज ही… कॉल करेगी" | fail (closed by caller; English reply to a Hinglish turn) | pass | language from the caller's last two messages, decided before the reply; generic repeated-word cleaner; goodbye found anywhere in the last sentence |
| S17 | (designed) asks interest rate, outstanding principal, foreclosure charge | fail | pass 2/2 | "say only what you were given" rule; callback needs a time from the caller |

\* Run 1 was after the G01–G03 fixes were already in.

Later runs (golden_4, golden_5) found two more model failures, now handled in code:
- **A tool call written as text** (`confirmidentity(who="borrower")`): spoken, nothing called, the call stalled in the greeting (G01). The guardrail drops it and re-prompts the model to make the call (at most twice per call).
- **Invented callback + narration** (S17 run 1): after its DOB guess was refused, the model booked "tomorrow at ten" and said "The caller hasn't actually provided their date of birth yet, so I shouldn't have…". `schedule_callback` now needs a time in the caller's own words; any sentence about "the caller/the user" is dropped.
- **Question then goodbye in one breath** ("Shall I send a payment link?" + goodbye, S17): `end_call` now waits silently if the reply it ends just asked a question.
Intent check on the live G09 call's lines (real NVIDIA model): 8/8 correct (5 close: "Oscar.", "हां ठीक है… मैं कर दूंगा", "कोई सवाल नहीं है", …; 3 continue: a question about the link, a part-payment question, "the amount is wrong"). Note: text-mode evals hang up right after the goodbye (no audio grace period), so the after-goodbye path is covered by e2e tests and this direct check, not by the golden replay.
After these: golden G01–G09 and S17 all pass (G01, G02, G07 2/2 in golden_5).

Golden run golden_8 (2026-12-18, all 13 cases × 1, NVIDIA): 11/13 passed every gate. G11 failed on the case file's own expected date (eval today is 16 Dec, so परसों = 18 Dec; fixed). G05 said goodbye twice ("Thank you for your time." not recognised as a goodbye; fixed) and showed a CJK word from the eval model ("call back安排"; now stripped). G06 ended in technical_failure from NVIDIA 502/429 errors, not agent logic. Rerun golden_9 (G05, G06, G11, G13): 4/4. Language runs lang_3/lang_4 (G13, G14, S01, S04, S11, S15): all pass after the fixes; S04 first failed on outcome (a salary-date promise recorded as hardship: the hardship rule was too eager, now fixed) and then on language (the agent copied the simulator's Hindi in Latin letters; Hindi must now be written in Devanagari). Also found that the report had never scored golden runs (it only read `S*` result files); fixed. One run per case is thin evidence: the next full pass should use 3 runs.

What run 1 found that the live calls had not shown:
- **"The user confirmed they are Amit Verma."** spoken to the caller (G06): the model narrating. Now dropped by the guardrail.
- **"कोई बात है, अर्जुन जी"** (G05): a new variant of the dropped नहीं; then, in run 2, the same without the comma. Each variant is now a replay line in the golden file.
- **A date of birth said during the greeting was refused** as "not answered" (G07), so the call never verified. The rule existed to stop the model guessing a DOB before the caller spoke; it now accepts an answer that contains a date.
- **G04 run 1 was partly the method's fault:** scripted lines can't adapt, so "Please send it" answered a question the agent hadn't asked, and the agent read "Yeah" as agreeing to money trouble (report_hardship). Trust scripted replays for "must never say" gates more than for outcome fields.

Limits: one run per case (two for G05), text level, one model. The provider failures of the
same day (HTTP 429 → technical_failure) are covered by unit tests (per-key failover), not here.

## Failures found so far (by the test suite, before any LLM run)

### 1. Text said just before verification could be treated as verified (guardrail, critical)

- **Found by:** the eval runner's own end-to-end test. A scripted model said "Thank you." and then
  called `verify_identity` in the same response. The line came out labelled *after* verification.
- **Cause:** the guardrail buffers LLM text to sentence boundaries and checked the *live*
  `state.verified` when it flushed. The verify tool can finish before the buffered text of the
  response that called it is flushed, so a model that said "Your EMI of twelve thousand…" and
  then called `verify_identity` would have had that line judged as verified and spoken.
- **Fix:** verification is now judged per response, in stream order. The filter snapshots its
  own flag when a response starts, and updates the flag only when a function result frame
  passes through it. The eval runner labels lines the same way.
- **Check:** regression test `test_text_from_the_response_that_calls_verify_counts_as_unverified`.
  Before the fix: the amount was spoken; after: replaced with the safe line.

### 2. Hindi shame-word filter matched inside the surname "Sharma" (guardrail)

- **Cause:** Python's `\b` treats Devanagari vowel signs as non-word characters, so `शर्म`
  ("shame", in the threat list) matched inside `शर्मा` (Sharma). Any Hindi sentence that used the
  borrower's name would have been dropped as a threat. Terms right before a danda (`।`) were also
  missed, because the danda sits inside the Devanagari block.
- **Fix:** custom word edges over the Devanagari block, with the danda excluded, plus NFC
  normalisation. Tests cover both cases.

### 3. Hindi-preferring borrowers would have been greeted by an English-only voice (dev chain)

- **Cause:** the dev TTS chain starts with Deepgram Aura, which is English-only. A call to a
  borrower whose `preferred_language` is Hindi opened with the Hindi greeting on that voice.
- **Fix:** voices that can speak the call's starting language are ordered first; a switch to
  Hindi mid-call moves to the first Hindi-capable voice. **Remaining weakness:** on the dev chain
  that is a *different* voice (ElevenLabs). The demo chain (Cartesia) keeps one voice for both
  languages.

### 4. The language metric itself miscounted Hindi (eval bug)

- **Cause:** it counted letters with `str.isalpha()`, which is false for Devanagari vowel signs, so
  Hindi lines scored as less Hindi than they were. A Hinglish line such as "आपके two-wheeler loan
  की EMI … Monday को due है।" was classified as English.
- **Fix:** count words, not letters (≥ 60% Devanagari words = Hindi, ≥ 15% = Hinglish).
  This is why the metric is rated medium trust.

## What to fix next

**TODO** from the first full pass. Known gaps already:

- Backchannels ("haan", "hmm") can interrupt the agent on the Flux path. Pipecat's minimum-words
  interruption strategy would fix this.
- Fixed phrases (fillers, closings) are synthesised live, not pre-cached. That costs time-to-first-audio on each one.
- The judge is uncalibrated: label 20 transcripts by hand and report agreement.
- No voice-level evals: barge-in stop time and Hindi end-of-turn behaviour are untested
  except by hand.
