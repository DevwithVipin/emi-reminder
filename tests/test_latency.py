"""Latency from a synthetic stereo recording with known gaps."""

import wave

import numpy as np

from lumen_agent.latency import analyse, summary

RATE = 16000


def tone(channel, start, end):
    t = np.arange(int(start * RATE), int(end * RATE))
    channel[t] = (3000 * np.sin(2 * np.pi * 220 * t / RATE)).astype(np.int16)


def test_latency_from_recording(tmp_path):
    rng = np.random.default_rng(0)
    left = rng.normal(0, 20, 12 * RATE).astype(np.int16)  # caller
    right = rng.normal(0, 20, 12 * RATE).astype(np.int16)  # agent
    tone(right, 0.2, 1.0)  # greeting: no caller turn before it
    tone(left, 1.5, 2.0); tone(left, 2.2, 2.5)  # a short pause inside one caller turn
    tone(right, 3.1, 4.0)  # 0.6 s after the caller stopped at 2.5
    tone(left, 4.5, 5.0)
    tone(right, 5.8, 7.5)  # 0.8 s
    tone(left, 6.5, 6.8)  # barge-in during agent speech: not a turn
    tone(left, 8.0, 8.5); tone(left, 9.0, 9.5)  # caller pauses 0.5 s and goes on
    tone(right, 10.0, 11.0)  # 0.5 s after the second part only
    path = tmp_path / "call.wav"
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(np.stack([left, right], axis=1).tobytes())
    lat = analyse(path)
    assert [round(v, 1) for v in lat] == [0.6, 0.8, 0.5]
    assert summary(lat).startswith("n=3  p50=600 ms")
    assert summary([]) == "no turns"
