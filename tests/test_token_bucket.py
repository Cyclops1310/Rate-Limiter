import asyncio

from ratelimiter import Algorithm

TB = Algorithm.TOKEN_BUCKET


async def test_burst_up_to_capacity_then_blocks(limiter, key):
    results = [await limiter.hit(key, "5/hour", TB) for _ in range(7)]
    assert [x.allowed for x in results] == [True] * 5 + [False] * 2
    assert [x.remaining for x in results[:5]] == [4, 3, 2, 1, 0]


async def test_refills_at_rate(limiter, key):
    rate = "10/second"  # capacity 10, 1 token per 100ms
    for _ in range(10):
        await limiter.hit(key, rate, TB)
    assert not (await limiter.hit(key, rate, TB)).allowed
    await asyncio.sleep(0.25)  # ~2.5 tokens
    allowed = sum([(await limiter.hit(key, rate, TB)).allowed for _ in range(5)])
    assert 2 <= allowed <= 3


async def test_retry_after_matches_refill(limiter, key):
    rate = "2/second"  # 1 token per 500ms
    await limiter.hit(key, rate, TB)
    await limiter.hit(key, rate, TB)
    blocked = await limiter.hit(key, rate, TB)
    assert not blocked.allowed
    assert 0.4 < blocked.retry_after <= 0.5
    await asyncio.sleep(blocked.retry_after + 0.02)
    assert (await limiter.hit(key, rate, TB)).allowed


async def test_never_exceeds_capacity_after_idle(limiter, key):
    rate = "3/second"
    await limiter.hit(key, rate, TB)
    await asyncio.sleep(1.5)  # would be 2 + 4.5 tokens without the cap
    allowed = sum([(await limiter.hit(key, rate, TB)).allowed for _ in range(6)])
    assert allowed == 3


async def test_ttl_is_time_to_full(limiter, r, key):
    await limiter.hit(key, "60/minute", TB)  # 1 token used, refills in 1s
    pttl = await r.pttl(limiter.redis_key(TB, key))
    assert 0 < pttl <= 1000
