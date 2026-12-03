"""DELIBERATELY BROKEN limiter, kept only as a contrast for the concurrency test.

Two bugs, both on purpose:
1. GET-then-INCR race: two requests can both read count=limit-1 and both get in.
2. Uses the app server's clock, so replicas with skewed clocks disagree on the window.
Also INCR and PEXPIRE are separate commands: a crash between them leaves a key with no TTL.
"""

import time

from redis.asyncio import Redis

from .rate import Rate


async def naive_hit(redis: Redis, key: str, rate: Rate) -> bool:
    window = int(time.time() * 1000) // rate.period_ms  # bug 2: local clock
    rkey = f"naive:{key}:{window}"
    count = int(await redis.get(rkey) or 0)  # read ...
    if count >= rate.limit:
        return False
    # bug 1: ... another client can INCR between our GET and this INCR
    await redis.incr(rkey)
    await redis.pexpire(rkey, rate.period_ms)
    return True
