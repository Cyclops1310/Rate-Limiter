import asyncio

from ratelimiter import Algorithm

from .conftest import sleep_until_window_offset

SW = Algorithm.SLIDING_WINDOW
FW = Algorithm.FIXED_WINDOW


async def test_allows_up_to_limit_then_blocks(limiter, key):
    results = [await limiter.hit(key, "5/hour", SW) for _ in range(7)]
    assert [x.allowed for x in results] == [True] * 5 + [False] * 2
    assert results[4].remaining == 0


async def test_ttl_covers_current_and_next_window(limiter, r, key):
    await limiter.hit(key, "5/minute", SW)
    pttl = await r.pttl(limiter.redis_key(SW, key))
    assert 60_000 < pttl <= 120_000  # still needed as "prev" during the next window


async def test_window_boundary_burst_fixed_allows_sliding_blocks(limiter, r, key):
    """The classic fixed-window flaw: limit at the end of one window, limit again
    right after the boundary. Sliding window weights the previous window and blocks."""
    rate = "10/second"
    await sleep_until_window_offset(r, 1000, 850)  # late in the window
    first_fixed = await asyncio.gather(*[limiter.hit(key, rate, FW) for _ in range(10)])
    first_slide = await asyncio.gather(*[limiter.hit(key, rate, SW) for _ in range(10)])
    assert all(x.allowed for x in first_fixed + first_slide)

    await sleep_until_window_offset(r, 1000, 50)  # just after the boundary
    second_fixed = await asyncio.gather(*[limiter.hit(key, rate, FW) for _ in range(10)])
    second_slide = await asyncio.gather(*[limiter.hit(key, rate, SW) for _ in range(10)])

    # Fixed window: a fresh counter -> another full burst (20 in ~200ms).
    assert sum(x.allowed for x in second_fixed) == 10
    # Sliding: estimate ~= 10 * 0.9 + 0 = 9, so at most 1 more fits right now.
    assert sum(x.allowed for x in second_slide) <= 1


async def test_retry_after_is_honest(limiter, r, key):
    await sleep_until_window_offset(r, 1000, 100)
    for _ in range(3):
        await limiter.hit(key, "3/second", SW)
    blocked = await limiter.hit(key, "3/second", SW)
    assert not blocked.allowed and blocked.retry_after > 0
    await asyncio.sleep(blocked.retry_after + 0.02)
    assert (await limiter.hit(key, "3/second", SW)).allowed


async def test_previous_window_weight(limiter, r, key):
    # 10/4s window. Fill 10 early in window N, then 25% into window N+1:
    # estimate = 10 * 0.75 = 7.5 -> 2 more allowed (8.5, 9.5), then blocked.
    # (Any landing point between 20% and 30% gives the same answer: timing slack.)
    rate = "10/4s"
    await sleep_until_window_offset(r, 4000, 100)
    assert all([(await limiter.hit(key, rate, SW)).allowed for _ in range(10)])
    await asyncio.sleep(2.0)  # move past the middle so the next wait lands in window N+1
    await sleep_until_window_offset(r, 4000, 1000)
    allowed = sum([(await limiter.hit(key, rate, SW)).allowed for _ in range(5)])
    assert allowed == 2
