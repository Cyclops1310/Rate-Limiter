"""FastAPI integration: `Depends(limit("100/minute", key=by_ip))`."""

import hashlib
import inspect
import math
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request, Response

from .limiter import Algorithm, RateLimiter, RateLimitResult
from .rate import parse_rate

KeyFunc = Callable[[Request], str | Awaitable[str]]


# ---- key functions: who is being limited -------------------------------------

def by_ip(request: Request) -> str:
    # Behind nginx this is the real client IP only because uvicorn runs with
    # --proxy-headers and nginx OVERWRITES X-Forwarded-For with $remote_addr
    # (so a client cannot spoof it by sending its own header).
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


def by_api_key(request: Request) -> str:
    api_key = request.headers.get("x-api-key")
    if not api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header")
    # Never store raw secrets in Redis key names (they show up in KEYS/MONITOR/logs).
    return "key:" + hashlib.sha256(api_key.encode()).hexdigest()[:16]


def by_user(request: Request) -> str:
    # Expects an auth dependency that ran earlier to set request.state.user_id.
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return f"user:{user_id}"


# ---- headers ------------------------------------------------------------------

def rate_limit_headers(result: RateLimitResult) -> dict[str, str]:
    headers = {
        "RateLimit-Limit": str(result.limit),
        "RateLimit-Remaining": str(result.remaining),
        "RateLimit-Reset": str(math.ceil(result.reset_after)),
    }
    if result.degraded:
        # Redis was unreachable; the fail mode decided. Makes fail-open visible.
        headers["X-RateLimit-Degraded"] = "true"
    return headers


# ---- the dependency -----------------------------------------------------------

def limit(
    rate: str,
    *,
    key: KeyFunc = by_ip,
    algorithm: Algorithm = Algorithm.SLIDING_WINDOW,
    scope: str | None = None,
) -> Callable[[Request, Response], Awaitable[RateLimitResult]]:
    """Build a FastAPI dependency that rate-limits a route.

    scope separates counters per route: the same IP gets an independent budget
    on /a and /b. Defaults to the route's path template (e.g. "/items/{id}").
    """
    parsed = parse_rate(rate)  # fail at import time on a bad rate string

    async def dependency(request: Request, response: Response) -> RateLimitResult:
        limiter: RateLimiter = request.app.state.rate_limiter

        identity = key(request)
        if inspect.isawaitable(identity):
            identity = await identity

        route = request.scope.get("route")
        scope_name = scope or getattr(route, "path", request.url.path)

        result = await limiter.hit(f"{scope_name}:{identity}", parsed, algorithm)
        headers = rate_limit_headers(result)

        if not result.allowed:
            # Headers set on `response` are lost when raising, so pass them here.
            headers["Retry-After"] = str(max(1, math.ceil(result.retry_after)))
            raise HTTPException(status_code=429, detail="Too Many Requests", headers=headers)

        response.headers.update(headers)
        return result

    return dependency
