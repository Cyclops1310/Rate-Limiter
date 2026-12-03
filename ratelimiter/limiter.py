"""Async Redis rate limiter: one atomic Lua script per algorithm."""

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from redis.asyncio import Redis
from redis.exceptions import NoScriptError, RedisError

from .rate import Rate, parse_rate

logger = logging.getLogger("ratelimiter")

_SCRIPTS_DIR = Path(__file__).parent / "scripts"


class Algorithm(StrEnum):
    FIXED_WINDOW = "fixed_window"
    SLIDING_WINDOW = "sliding_window"
    TOKEN_BUCKET = "token_bucket"


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: float  # seconds until a retry can succeed (0 when allowed)
    reset_after: float  # seconds until the limit fully resets / window rolls
    degraded: bool = False  # True when Redis was unavailable and fail mode decided


@dataclass(frozen=True)
class _Script:
    source: str
    sha: str


def _load_script(algorithm: Algorithm) -> _Script:
    source = (_SCRIPTS_DIR / f"{algorithm.value}.lua").read_text(encoding="utf-8")
    # Redis identifies cached scripts by SHA1 of the source, so we can compute it
    # locally and call EVALSHA without a round trip to SCRIPT LOAD first.
    return _Script(source=source, sha=hashlib.sha1(source.encode()).hexdigest())


class RateLimiter:
    def __init__(
        self,
        redis: Redis,
        *,
        prefix: str = "rl",
        timeout: float = 0.1,
        fail_open: bool = True,
    ) -> None:
        self.redis = redis
        self.prefix = prefix
        self.timeout = timeout
        self.fail_open = fail_open
        # Read from disk once per process, not per request.
        self._scripts = {alg: _load_script(alg) for alg in Algorithm}

    def redis_key(self, algorithm: Algorithm, key: str) -> str:
        # Algorithm is part of the key: the three scripts store different hash layouts.
        return f"{self.prefix}:{algorithm.value}:{key}"

    async def load_scripts(self) -> None:
        """Warm Redis' script cache at startup. Optional: hit() falls back to EVAL."""
        for script in self._scripts.values():
            await self.redis.script_load(script.source)

    async def hit(
        self,
        key: str,
        rate: Rate | str,
        algorithm: Algorithm = Algorithm.SLIDING_WINDOW,
    ) -> RateLimitResult:
        """Count one request for `key` and say whether it is allowed."""
        if isinstance(rate, str):
            rate = parse_rate(rate)

        if algorithm is Algorithm.TOKEN_BUCKET:
            args = (rate.limit, repr(rate.per_ms))  # capacity, tokens per ms
        else:
            args = (rate.limit, rate.period_ms)

        script = self._scripts[algorithm]
        try:
            # A slow Redis must not make every request slow: cap the wait.
            async with asyncio.timeout(self.timeout):
                raw = await self._run(script, self.redis_key(algorithm, key), args)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("rate limiter degraded (%s): %r", "open" if self.fail_open else "closed", exc)
            return self._degraded(rate)

        allowed, remaining, retry_ms, reset_ms = (int(x) for x in raw)
        return RateLimitResult(
            allowed=bool(allowed),
            limit=rate.limit,
            remaining=max(0, remaining),
            retry_after=retry_ms / 1000,
            reset_after=reset_ms / 1000,
        )

    async def _run(self, script: _Script, key: str, args: tuple) -> list:
        try:
            # Normal path: send only the 40-char SHA, not the whole script.
            return await self.redis.evalsha(script.sha, 1, key, *args)
        except NoScriptError:
            # Redis restarted / SCRIPT FLUSH / new replica: send the source once.
            # EVAL also caches it, so the next call goes back to EVALSHA.
            return await self.redis.eval(script.source, 1, key, *args)

    def _degraded(self, rate: Rate) -> RateLimitResult:
        if self.fail_open:
            # Availability over strictness: let traffic through while Redis is down.
            return RateLimitResult(True, rate.limit, rate.limit, 0.0, 0.0, degraded=True)
        # Strictness over availability: reject, ask the client to retry shortly.
        return RateLimitResult(False, rate.limit, 0, 1.0, 1.0, degraded=True)
