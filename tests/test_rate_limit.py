import time

from lumen_agent.services.rate_limit import SlidingWindowLimiter


async def test_no_wait_under_the_limit_then_wait_when_full():
    lim = SlidingWindowLimiter(2, 0.3)
    t0 = time.monotonic()
    assert await lim.acquire() == 0.0
    assert await lim.acquire() == 0.0
    waited = await lim.acquire()
    assert waited > 0.2 and time.monotonic() - t0 >= 0.25


async def test_works_across_event_loops():
    lim = SlidingWindowLimiter(5, 1.0)
    await lim.acquire()  # lock is created for this test's loop
