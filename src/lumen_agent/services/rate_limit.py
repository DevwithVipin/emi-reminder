"""Per-provider request limits, shared by everything in the process.

A sliding window: a request waits only if the provider's window is already full, so normal
calls see no added delay. The agent's fallback LLM, the eval simulator and the judge all use
NVIDIA's free API, so they draw on the same window instead of each tripping 429s.

Limits are the free-tier figures checked on 2026-12-16 (several unverified); a 429 still
fails over to the next provider.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque

# provider -> (max requests, window seconds)
LIMITS: dict[str, tuple[int, float]] = {
    "mistral": (1, 1.05),  # Experiment plan: about 1 request/second
    "groq": (30, 60.0),  # requests/minute; there is also a small daily cap
    "nvidia": (38, 60.0),  # about 40/minute, kept slightly under
    "gemini": (10, 60.0),
}


class SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_s: float):
        self.max_requests = max_requests
        self.window_s = window_s
        self._sent: deque[float] = deque()
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def acquire(self) -> float:
        """Wait for a free slot; returns the seconds waited."""
        loop = asyncio.get_running_loop()
        if self._loop is not loop:  # a lock belongs to one event loop
            self._lock, self._loop = asyncio.Lock(), loop
        waited = 0.0
        async with self._lock:
            while True:
                now = time.monotonic()
                while self._sent and now - self._sent[0] >= self.window_s:
                    self._sent.popleft()
                if len(self._sent) < self.max_requests:
                    self._sent.append(now)
                    return waited
                pause = self.window_s - (now - self._sent[0]) + 0.01
                waited += pause
                await asyncio.sleep(pause)


_limiters: dict[str, SlidingWindowLimiter] = {}


def limiter(provider: str) -> SlidingWindowLimiter | None:
    """One window per key: "nvidia#2" (the second NVIDIA key) has its own, with NVIDIA's limit."""
    base = provider.split("#", 1)[0]
    if base not in LIMITS:
        return None
    if provider not in _limiters:
        _limiters[provider] = SlidingWindowLimiter(*LIMITS[base])
    return _limiters[provider]


async def acquire(provider: str) -> float:
    lim = limiter(provider)
    return await lim.acquire() if lim else 0.0
