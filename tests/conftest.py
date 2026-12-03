import asyncio
import os
import uuid

import pytest
import pytest_asyncio
import redis.asyncio as redis

from ratelimiter import RateLimiter

# DB 15 keeps test data away from the demo app (DB 0).
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/15")


@pytest_asyncio.fixture
async def r():
    """A clean Redis connection per test. Fails loudly if Redis isn't running."""
    client = redis.from_url(REDIS_URL, decode_responses=True)
    try:
        await client.ping()
    except redis.ConnectionError:
        await client.aclose()
        pytest.fail(f"Redis not reachable at {REDIS_URL}. Run: docker compose up -d redis")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest_asyncio.fixture
async def limiter(r):
    return RateLimiter(r, timeout=1.0)


@pytest.fixture
def key():
    return f"test-{uuid.uuid4().hex[:8]}"


async def redis_now_ms(client) -> int:
    seconds, micros = await client.time()
    return seconds * 1000 + micros // 1000


async def sleep_until_window_offset(client, window_ms: int, offset_ms: int) -> None:
    """Sleep until Redis' clock is `offset_ms` into a window of length `window_ms`."""
    now = await redis_now_ms(client)
    wait = (offset_ms - now % window_ms) % window_ms
    await asyncio.sleep(wait / 1000)
