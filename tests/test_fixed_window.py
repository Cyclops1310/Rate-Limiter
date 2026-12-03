import asyncio

from ratelimiter import Algorithm

from .conftest import sleep_until_window_offset

FW = Algorithm.FIXED_WINDOW


async def test_allows_up_to_limit_then_blocks(limiter, key):
    results = [await limiter.hit(key, "5/hour", FW) for _ in range(7)]
    assert [x.allowed for x in results] == [True] * 5 + [False] * 2
    assert [x.remaining for x in results[:5]] == [4, 3, 2, 1, 0]
    assert results[5].retry_after > 0


async def test_rejected_requests_do_not_increment(limiter, r, key):
    for _ in range(10):
        await limiter.hit(key, "3/hour", FW)
    assert await r.hget(limiter.redis_key(FW, key), "c") == "3"


async def test_resets_in_next_window(limiter, r, key):
    await sleep_until_window_offset(r, 1000, 100)  # start early in a 1s window
    assert all([(await limiter.hit(key, "2/second", FW)).allowed for _ in range(2)])
    blocked = await limiter.hit(key, "2/second", FW)
    assert not blocked.allowed
    await asyncio.sleep(blocked.retry_after + 0.02)
    assert (await limiter.hit(key, "2/second", FW)).allowed


async def test_ttl_is_set_and_bounded_by_window(limiter, r, key):
    await limiter.hit(key, "5/minute", FW)
    pttl = await r.pttl(limiter.redis_key(FW, key))
    assert 0 < pttl <= 60_000


async def test_keys_are_independent(limiter, key):
    for _ in range(3):
        await limiter.hit(key + "a", "3/hour", FW)
    assert not (await limiter.hit(key + "a", "3/hour", FW)).allowed
    assert (await limiter.hit(key + "b", "3/hour", FW)).allowed
