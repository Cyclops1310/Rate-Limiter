import asyncio

import pytest
import redis.asyncio as redis

from ratelimiter import Algorithm, RateLimiter

from .conftest import REDIS_URL


@pytest.mark.parametrize("algorithm", list(Algorithm))
async def test_noscript_falls_back_to_eval(limiter, r, key, algorithm):
    await r.script_flush()  # simulates a Redis restart: script cache is empty
    result = await limiter.hit(key, "5/minute", algorithm)
    assert result.allowed
    # EVAL re-cached it, so EVALSHA works again.
    assert (await r.script_exists(limiter._scripts[algorithm].sha)) == [True]


async def test_load_scripts_caches_all(limiter, r):
    await r.script_flush()
    await limiter.load_scripts()
    shas = [s.sha for s in limiter._scripts.values()]
    assert await r.script_exists(*shas) == [True] * len(shas)


def _unreachable_client():
    # Nothing listens on this port: behaves like Redis being down.
    return redis.from_url("redis://127.0.0.1:6390/0", socket_connect_timeout=0.2)


async def test_fail_open_when_redis_down(key):
    client = _unreachable_client()
    limiter = RateLimiter(client, timeout=0.3, fail_open=True)
    result = await limiter.hit(key, "1/minute")
    assert result.allowed and result.degraded
    await client.aclose()


async def test_fail_closed_when_redis_down(key):
    client = _unreachable_client()
    limiter = RateLimiter(client, timeout=0.3, fail_open=False)
    result = await limiter.hit(key, "1/minute")
    assert not result.allowed and result.degraded and result.retry_after > 0
    await client.aclose()


async def test_slow_redis_hits_timeout(r, key):
    """CLIENT PAUSE makes Redis stop answering: the limiter must give up fast."""
    client = redis.from_url(REDIS_URL)
    limiter = RateLimiter(client, timeout=0.05, fail_open=False)
    await limiter.hit(key, "5/minute")  # open the connection first
    await r.client_pause(400)
    loop = asyncio.get_running_loop()
    start = loop.time()
    result = await limiter.hit(key, "5/minute")
    elapsed = loop.time() - start
    assert result.degraded and not result.allowed
    assert elapsed < 0.2
    await asyncio.sleep(0.4)  # let the pause end before cleanup
    await client.aclose()


async def test_recovers_after_redis_comes_back(r, key):
    client = redis.from_url(REDIS_URL)
    limiter = RateLimiter(client, timeout=0.05)
    await limiter.hit(key, "5/minute")
    await r.client_pause(300)
    assert (await limiter.hit(key, "5/minute")).degraded
    await asyncio.sleep(0.35)
    # The timed-out connection was dropped, so the limiter has to reconnect.
    # It should recover within a few attempts, without a restart.
    for _ in range(20):
        result = await limiter.hit(key, "5/minute")
        if not result.degraded:
            break
        await asyncio.sleep(0.1)
    assert not result.degraded and result.allowed
    await client.aclose()
