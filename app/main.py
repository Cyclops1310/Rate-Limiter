"""Demo API protected by the rate limiter."""

import logging
import os
import socket
from contextlib import asynccontextmanager

import redis.asyncio as redis
from fastapi import Depends, FastAPI, HTTPException, Request

from ratelimiter import Algorithm, RateLimiter, parse_rate
from ratelimiter.dependency import by_api_key, by_ip, by_user, limit
from ratelimiter.naive import naive_hit

INSTANCE = socket.gethostname()  # shows which replica answered

logging.basicConfig(level=logging.INFO)


def _redis_url() -> str:
    if url := os.getenv("REDIS_URL"):
        return url
    # Platforms like Render expose host and port separately.
    if host := os.getenv("REDIS_HOST"):
        return f"redis://{host}:{os.getenv('REDIS_PORT', '6379')}/0"
    return "redis://localhost:6379/0"


def _limiter_from_env() -> RateLimiter:
    timeout = int(os.getenv("RATE_LIMIT_TIMEOUT_MS", "100")) / 1000
    # Bounded pool: a burst of N requests reuses a few connections instead of
    # opening N new ones at once (a connection storm slows Redis for everyone).
    pool = redis.BlockingConnectionPool.from_url(
        _redis_url(),
        max_connections=int(os.getenv("REDIS_MAX_CONNECTIONS", "32")),
        socket_timeout=timeout,
        socket_connect_timeout=timeout,
    )
    client = redis.Redis(connection_pool=pool)
    fail_open = os.getenv("RATE_LIMIT_FAIL_MODE", "open").lower() != "closed"
    return RateLimiter(client, timeout=timeout, fail_open=fail_open)


def create_app(limiter: RateLimiter | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        owned = limiter is None
        app.state.rate_limiter = limiter or _limiter_from_env()
        try:
            await app.state.rate_limiter.load_scripts()
        except Exception as exc:  # Redis down at boot must not stop the API
            logging.warning("could not preload Lua scripts: %r", exc)
        yield
        if owned:
            await app.state.rate_limiter.redis.aclose()

    app = FastAPI(title="Distributed Rate Limiter demo", lifespan=lifespan)

    async def fake_auth(request: Request) -> None:
        # Stand-in for real auth: "Authorization: Bearer <user-id>".
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:]:
            raise HTTPException(status_code=401, detail="Send 'Authorization: Bearer <user-id>'")
        request.state.user_id = auth[7:]

    @app.get("/")
    async def index():
        return {
            "instance": INSTANCE,
            "endpoints": {
                "/api/fixed": "10/minute per IP, fixed window",
                "/api/sliding": "10/minute per IP, sliding window counter",
                "/api/token": "burst 5, refills 1 token / 2s per IP, token bucket",
                "/api/key": "50/hour per X-API-Key, token bucket",
                "/api/me": "20/minute per user (Authorization: Bearer <id>)",
                "/api/naive": "50/hour per X-API-Key, BROKEN GET-then-INCR (for contrast)",
                "/unlimited": "no limiter (benchmark baseline)",
            },
        }

    @app.get("/health")
    async def health():
        return {"status": "ok", "instance": INSTANCE}

    @app.get("/unlimited")
    async def unlimited():
        return {"instance": INSTANCE}

    @app.get("/api/fixed")
    async def fixed(rl=Depends(limit("10/minute", algorithm=Algorithm.FIXED_WINDOW))):
        return {"instance": INSTANCE, "remaining": rl.remaining}

    @app.get("/api/sliding")
    async def sliding(rl=Depends(limit("10/minute", algorithm=Algorithm.SLIDING_WINDOW))):
        return {"instance": INSTANCE, "remaining": rl.remaining}

    @app.get("/api/token")
    async def token(rl=Depends(limit("5/10s", algorithm=Algorithm.TOKEN_BUCKET))):
        return {"instance": INSTANCE, "remaining": rl.remaining}

    @app.get("/api/key")
    async def per_key(
        rl=Depends(limit("50/hour", key=by_api_key, algorithm=Algorithm.TOKEN_BUCKET)),
    ):
        return {"instance": INSTANCE, "remaining": rl.remaining}

    @app.get("/api/me", dependencies=[Depends(fake_auth)])
    async def me(request: Request, rl=Depends(limit("20/minute", key=by_user))):
        return {"instance": INSTANCE, "user": request.state.user_id, "remaining": rl.remaining}

    naive_rate = parse_rate("50/hour")

    @app.get("/api/naive")
    async def naive(request: Request):
        allowed = await naive_hit(
            request.app.state.rate_limiter.redis, by_api_key(request), naive_rate
        )
        if not allowed:
            raise HTTPException(status_code=429, detail="Too Many Requests")
        return {"instance": INSTANCE}

    # High limit so every request is admitted: measures limiter overhead only.
    @app.get("/api/bench")
    async def bench(rl=Depends(limit("1000000/minute", key=by_ip))):
        return {"instance": INSTANCE}

    return app


app = create_app()
