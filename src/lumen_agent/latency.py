"""Voice-to-voice latency from call recordings: end of caller speech → start of agent speech.

    uv run python -m lumen_agent.latency runs/recordings/*.wav

Each call is recorded as a stereo WAV (left: caller as the server received it, after the
browser's echo cancellation; right: agent audio as sent). This is the most trustworthy latency
number we have: it includes end-of-turn detection, LLM, guardrail and TTS, everything except
the network leg to the browser and the browser's playout buffer (tens of ms on localhost), so
it slightly understates what the caller hears.

Speech is found with a per-channel energy threshold (relative to the channel's noise floor),
not a model. A turn counts only when the agent starts after the caller stops with no caller
speech in between and no agent speech at the moment the caller stopped (so barge-ins and
backchannels are excluded).
"""

from __future__ import annotations

import argparse
import statistics
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FRAME_MS = 20
MIN_SPEECH_MS = 120  # shorter bursts are clicks or breaths
FILL_GAP_MS = 300  # pauses shorter than this are inside one stretch of speech
MAX_LATENCY_S = 6.0


@dataclass
class Segment:
    start: float
    end: float


def active_frames(samples: np.ndarray, rate: int) -> np.ndarray:
    n = int(rate * FRAME_MS / 1000)
    frames = samples[: len(samples) // n * n].astype(np.float64).reshape(-1, n)
    rms = np.sqrt((frames**2).mean(axis=1))
    floor = np.percentile(rms, 10) if len(rms) else 0.0
    threshold = max(floor * 4.0, 200.0)  # int16 scale
    return rms > threshold


def segments(active: np.ndarray) -> list[Segment]:
    fill = FILL_GAP_MS // FRAME_MS
    min_len = MIN_SPEECH_MS // FRAME_MS
    out: list[list[int]] = []
    i, n = 0, len(active)
    while i < n:
        if not active[i]:
            i += 1
            continue
        j = i
        while j < n and active[j]:
            j += 1
        if out and i - out[-1][1] <= fill:
            out[-1][1] = j
        else:
            out.append([i, j])
        i = j
    sec = FRAME_MS / 1000
    return [Segment(a * sec, b * sec) for a, b in out if b - a >= min_len]


def turn_latencies(caller: list[Segment], agent: list[Segment]) -> list[float]:
    lat = []
    for c in caller:
        if any(a.start <= c.end < a.end for a in agent):
            continue  # agent was talking when the caller stopped: overlap, not a turn
        nxt = next((a for a in agent if a.start >= c.end), None)
        if nxt is None:
            continue
        if any(c.end < o.start < nxt.start for o in caller):
            continue  # the caller spoke again before the agent answered
        gap = nxt.start - c.end
        if gap <= MAX_LATENCY_S:
            lat.append(round(gap, 3))
    return lat


def analyse(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as f:
        if f.getnchannels() != 2 or f.getsampwidth() != 2:
            raise ValueError(f"{path}: expected 16-bit stereo")
        rate = f.getframerate()
        data = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).reshape(-1, 2)
    caller = segments(active_frames(data[:, 0], rate))
    agent = segments(active_frames(data[:, 1], rate))
    return turn_latencies(caller, agent)


def summary(values: list[float]) -> str:
    if not values:
        return "no turns"
    ms = sorted(v * 1000 for v in values)
    p90 = ms[min(len(ms) - 1, int(round(0.9 * (len(ms) - 1))))]
    return f"n={len(ms)}  p50={statistics.median(ms):.0f} ms  p90={p90:.0f} ms  max={ms[-1]:.0f} ms"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", type=Path)
    args = p.parse_args()
    everything: list[float] = []
    for path in args.files:
        try:
            values = analyse(path)
        except Exception as e:
            print(f"{path.name}: skipped ({e})")
            continue
        everything += values
        print(f"{path.name}: {summary(values)}")
    if len(args.files) > 1:
        print(f"ALL: {summary(everything)}")


if __name__ == "__main__":
    main()
