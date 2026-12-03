"""N parallel clients on separate connections (like separate app replicas)
must never admit more than the limit."""

import asyncio

import pytest
import redis.asyncio as redis

from ratelimiter import Algorithm, RateLimiter, parse_rate
from ratelimiter.naive import naive_hit

from .conftest import REDIS_URL

LIMIT = 50
REQUESTS = 300
REPLICAS = 3


@pytest.fixture
async def replicas(r):
    # Each "replica" gets its own bounded pool, like a real app process would.
    clients = [
        redis.Redis(connection_pool=redis.BlockingConnectionPool.from_url(REDIS_URL, max_connections=20))
        for _ in range(REPLICAS)
    ]
    yield clients
    for c in clients:
        await c.aclose()


@pytest.mark.parametrize("algorithm", list(Algorithm))
async def test_lua_limiter_admits_exactly_limit(replicas, key, algorithm):
    # fail_open=False: a Redis hiccup must never be miscounted as an admission.
    limiters = [RateLimiter(c, timeout=10.0, fail_open=False) for c in replicas]
    # Long period so the whole test sits in one window / refill is negligible.
    rate = f"{LIMIT}/day"
    results = await asyncio.gather(
        *[limiters[i % REPLICAS].hit(key, rate, algorithm) for i in range(REQUESTS)]
    )
    assert not any(x.degraded for x in results)
    assert sum(x.allowed for x in results) == LIMIT


async def test_naive_get_then_incr_over_admits(replicas, key):
    """Contrast: the same load against GET-then-INCR lets far more than LIMIT through."""
    rate = parse_rate(f"{LIMIT}/day")
    results = await asyncio.gather(
        *[naive_hit(replicas[i % REPLICAS], key, rate) for i in range(REQUESTS)]
    )
    allowed = sum(results)
    print(f"naive limiter admitted {allowed} of {REQUESTS} with limit {LIMIT}")
    assert allowed > LIMIT
