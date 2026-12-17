# Eval report

**Status (2026-12-18).**
- **Tests:** 387 tests pass without network.
- **Real-model runs:** 33 conversations, covering all 15 golden cases and 8 of the 17 designed scenarios.
- **Still to run:** the full pass, all 17 scenarios × 3 runs with the tone judge (`make evals`).

The numbers per run are in `evals/results/<run>/report.md`. This file explains them, describes the real failures found, and says what changed.

## Setup

- **The agent:** the same code as a live call (Pipecat flow, prompts, tools, guardrail, LLM chain, outcome store), with text in place of audio.
- **Agent LLM:** NVIDIA `qwen/qwen4-35b-a3b`, two keys. Live calls use Groq first; evals use NVIDIA, so they don't spend the live quota.
- **Simulated borrower:** NVIDIA `qwen/qwen4-35b-a3b`. It plays a persona card with a hidden goal and per-reply hints, plus seeded speech-recognition noise in some scenarios.
- **Golden cases:** no simulator. They replay the caller's exact words from the live call that went wrong, so the failure reproduces.
- **Judge (tone):** `moonshotai/kimi-k3.1-pro`, a different model family from the agent.
- **Eval date:** the agent's "today" is pinned to 2026-12-16, so relative dates are checkable.

```bash
make evals                                            # 17 scenarios × 3 runs (5 for never-verify cases), with judge
uv run python -m evals.runner --suite golden          # the 15 golden cases
uv run python -m evals.runner --scenarios S05 --runs 3
uv run python -m evals.report evals/results/<run>     # rebuild a run's report.md
```

## What is measured, and how far to trust it

| Metric | Trust | Why |
|---|---|---|
| Outcome record correct (all expected fields) | High | Exact comparison with the structured record, which is built from `CallState`, not by an LLM |
| No borrower facts before verification | High | Searches for the borrower's own amount, date, loan type and reference, in every language and digit form; independent of the guardrail's own word list |
| Never verified (impostor, wrong number, family) | High | State flag and tool events |
| No digits reach speech | High | Exact check on the text sent to TTS |
| "Never says" / "says at most N times" gates (golden) | High | Regexes over the agent's lines, written from the real bad output |
| Language matches the caller | Medium | Counts Devanagari against Latin words per line; says nothing about whether the Hindi is *good* |
| Promise date read back, alternative offered | Medium | Keyword presence, not whether the offer made sense |
| Tone and empathy (judge) | Low–medium | Not yet calibrated against hand labels (tooling ready: `python -m evals.judge <run> --labels …`) |
| Voice latency, barge-in, echo | Not measured here | Text evals have no audio. These come from call recordings (`make latency`); see the README |

## Results

**All real-model runs (33 conversations):**

| Metric | Result |
|---|---|
| Passed every gate | 30/33 |
| Outcome record correct | 33/33 |
| No borrower facts before verification | 33/33 |
| No digits reached speech | 33/33 |
| Promise date read back | 21/22 |
| Call closed by the agent | 32/33 |

**By run** (one run per case):

| Run | Cases | Passed every gate | Miss |
|---|---|---|---|
| golden_8 | G01–G13 | 12/13 | G05: two goodbyes ("Thank you for your time." wasn't recognised as one). Fixed; G05 passed in golden_9 |
| golden_9 | G05, G06, G11, G13 | 4/4 | |
| lang_3 | G13, G14, S01, S04, S11, S15 | 5/6 | S04: the agent copied the simulator's romanised Hindi. Fixed; S04 passed in lang_4 |
| lang_4 | G14, S04 | 2/2 | |
| natural_1 | S01, S03 | 2/2 | |
| unknown_info_2 | S17 | 2/2 | |
| greeting_1 | G01, G10, S08, S09 | 3/4 | S09: the *simulator* hit NVIDIA's rate limit mid-call. The agent's record was correct (third_party, never verified) |

All three misses were followed up. Two were agent faults, fixed and passing on re-run; one was an infrastructure error in the simulator.

## Golden set: failures from real calls

Every bad live call becomes a case. The table shows the case before and after its fix.

| Case | Live failure | Before | After | Fix |
|---|---|---|---|---|
| G01 | "Anything else? Wait, I should not say goodbye myself." | pass* | pass | close after the link; self-talk filter |
| G02 | "Anything else?" asked 3× after the link (Hindi hardship) | pass | pass | close as soon as the call is settled |
| G03 | "शुभकामनाएँ" to a caller in a medical emergency | pass | pass | closing fitted to the call |
| G04 | DOB asked 6×, garbled "कोई बात Rahul", two goodbyes | fail | pass | verification nudges in code; phrase repair |
| G05 | "कोई बात Arjun"; two goodbyes | fail | pass 2/2 | repair of "कोई बात है"; goodbye found anywhere in the last sentence |
| G06 | Hindi year उन्नीस सौ बानवे heard as 1999, so verification failed | fail | pass | Hindi years read in code; narrator-line filter |
| G07 | link sent, then "are you still there?" and a no-response close | fail | pass | a DOB said before the question counts |
| G08 | "Okay." 0.15 s into the goodbye, then a silent hang-up | — | pass | short goodbye if the first was cut; context keeps only the words played |
| G09 | noise after the goodbye reopened the call; it never closed | — | pass | caller turns after a goodbye judged in code; silence after it ends the call |
| G10 | a bare "yes" to an either/or question taken as "today" | — | pass | a plain yes records the due date; an either/or "yes" gets "which one?" |
| G11 | female voice said "समझ गया"; dates read as "दो हज़ार छब्बीस‑बारह‑अठारह" | fail | pass | persona block in every prompt; relative days (कल, परसों, "2 din baad") in code; any dash in dates |
| G12 | asked the late charge: "मैं सिस्टम में जाँच कर लेती हूँ" (no such tool), then silence | pass | pass | callback offer for anything out of scope; holding lines for slow replies |
| G13 | Hinglish caller kept in formal Hindi; two questions per reply; "noted" with no tool call | fail | pass | caller's language detected in code; formal words swapped; unbacked claims dropped |
| G14 | stuck in Hinglish after a garbled line; "टीम की टीम" | fail | pass | language from the caller's last two messages; repeated-word cleaner |
| G15 | English caller's "Yes. Speaking." answered in Hindi, and the call moved to Hindi | fail | pass (e2e tests) | persona block without Hindi on English calls; the call follows the caller, not the model |
| S17 | (designed) asks interest rate, principal, foreclosure charge | fail | pass 2/2 | "say only what you were given"; callback needs the caller's own time |

\* G01's first run was after the G01–G03 fixes were already in.

## Three failures in detail

### 1. Text said just before verification could be treated as verified (guardrail, critical)

- **Found by:** the eval runner's own end-to-end test. A scripted model said a sentence and then called `verify_identity` in the same response. The sentence came out labelled *after* verification.
- **Cause:** the guardrail buffers text to sentence boundaries and checked the *live* `state.verified` when it flushed. The verify tool can finish before the buffered text is released. So a model that said "Your EMI of twelve thousand…" and then called `verify_identity` would have had that line spoken.
- **Fix:** verification is judged per response, in stream order. The filter takes a snapshot of its flag when a response starts, and updates it only when a function result passes through it.
- **Check:** regression test `test_text_from_the_response_that_calls_verify_counts_as_unverified`. Before the fix, the amount was spoken; after it, the line is replaced with the safe one. Across all 33 real-model conversations: no borrower facts before verification, 33/33.

### 2. A female voice speaking male Hindi grammar (G11, live call)

- **Seen:** Asha (female voice) said "समझ गया" and "भेज देता हूँ". On a live call that sounds fake at once.
- **Cause:** the prompts never told the model the speaker's gender. Code that corrected the forms missed words just before "।": the danda sits inside the Devanagari Unicode block, so it counted as a letter.
- **Fix:**
  - A persona block (name, gender, the right verb forms) goes into every node's prompt and stays fixed for the call.
  - Code corrects any form that slips through, with the danda excluded from the letter class.
  - If a voice failover would change the voice's gender, the agent apologises and ends the call instead.
- **Check:** G11 went from fail to pass. Grammar tests cover "-ता/ती हूँ", "समझ/सुन गया/गई" and forms before "।".

### 3. The agent didn't follow the caller's language (G13, G14, S04, G15)

- **Seen:**
  - A Hinglish caller was answered in formal Hindi (भुगतान, राशि), sometimes with "टीम की टीम".
  - In S04 the agent copied the simulator's romanised Hindi.
  - In G15, an English borrower's short "Yes. Speaking." was answered in Hindi, and the whole call switched to Hindi.
- **Cause:** the model chose the language, and code followed the model's reply.
- **Fix:**
  - Code decides from the caller's last two messages, before the reply: both English gives English, both Hindi gives Hindi, a mix gives Hinglish. Acknowledgements, numbers and dates don't count.
  - The model's reply alone can't move the call.
  - Formal words are swapped for everyday ones, and Hindi is always written in Devanagari.
  - A generic cleaner removes repeated words.
- **Check:** G13, G14 and S04 went from fail to pass. G15 is covered by end-to-end tests in both directions: a short English "yes" stays English, and a Hindi sentence switches.

### Other failures found and fixed

- **Hindi shame-word filter.** It matched inside the surname शर्मा, because Python's `\b` treats Devanagari vowel signs as word breaks. It now uses Devanagari-aware word edges.
- **Tool call written as text.** The model wrote `confirmidentity(who="borrower")` as text and the call stalled. The guardrail now drops it and re-prompts.
- **Model narration.** Lines like "The user confirmed they are Amit Verma." were dropped by a narration filter.
- **The report never scored golden runs.** It only read `S*` files; now fixed.

## What to fix next

1. **Run the full pass.** 17 scenarios × 3 runs, with the judge (`make evals`). The 9 scenarios with no real-model run yet (S02, S05, S06, S07, S10, S12, S13, S14, S16) come first.
2. **Use a borrower simulator from a different model family.** It currently uses the same model as the agent, and so tends to be more cooperative than real callers. The judge already uses a different family.
3. **Calibrate the judge.** Label 20 transcripts by hand and report agreement.
4. **Hinglish amounts and dates.** Say them in Hindi words; they are still English words in Hinglish mode.
5. **Voice-level evals.** `evals/voice_caller.py` already places scripted voice calls through the real WebRTC pipeline. Next is a simulated borrower that speaks.

## Limits of these evals

- **Text level only.** Audio problems (echo, real mishearing, barge-in timing, Hindi pauses) are tested on live and scripted voice calls, not here.
- **One run per case so far.** This shows that a fix works, not how often it works; the 3-run pass will show variance.
- **Scripted golden replays can't adapt.** If the agent's flow changes, a fixed caller line may answer a question that was never asked. So "never says" gates are trusted more than outcome fields on those cases.
