"""End-to-end: many parallel clients -> nginx -> 3 API replicas -> one Redis.

Needs the full stack:  docker compose up -d --build --wait
Run:                   STACK_URL=http://localhost:8080 pytest tests/integration -s
"""

import asyncio
import os
import uuid
from collections import Counter

import httpx
import pytest

STACK_URL = os.getenv("STACK_URL")
pytestmark = pytest.mark.skipif(not STACK_URL, reason="set STACK_URL to run against the compose stack")

LIMIT = 50  # /api/key and /api/naive are both 50/hour per API key
REQUESTS = 400
CONCURRENCY = 100


async def _blast(path: str) -> tuple[int, Counter]:
    api_key = uuid.uuid4().hex  # fresh budget for this run
    sem = asyncio.Semaphore(CONCURRENCY)
    limits = httpx.Limits(max_connections=CONCURRENCY, max_keepalive_connections=CONCURRENCY)
    async with httpx.AsyncClient(base_url=STACK_URL, limits=limits, timeout=30) as client:

        async def one():
            async with sem:
                return await client.get(path, headers={"X-API-Key": api_key})

        responses = await asyncio.gather(*[one() for _ in range(REQUESTS)])
    statuses = Counter(r.status_code for r in responses)
    assert set(statuses) <= {200, 429}, f"unexpected statuses: {statuses}"
    degraded = sum(r.headers.get("x-ratelimit-degraded") == "true" for r in responses)
    assert degraded == 0, f"{degraded} responses decided by fail mode, not Redis"
    ok = [r for r in responses if r.status_code == 200]
    return len(ok), Counter(r.json()["instance"] for r in ok)


async def test_lua_limiter_exact_across_replicas():
    allowed, per_instance = await _blast("/api/key")
    print(f"\nLua limiter: {allowed}/{REQUESTS} allowed, per replica: {dict(per_instance)}")
    assert len(per_instance) == 3, "traffic should be spread over all 3 replicas"
    assert allowed == LIMIT


async def test_naive_limiter_over_admits_across_replicas():
    allowed, per_instance = await _blast("/api/naive")
    print(f"\nNaive GET-then-INCR: {allowed}/{REQUESTS} allowed (limit {LIMIT}), per replica: {dict(per_instance)}")
    assert allowed > LIMIT
