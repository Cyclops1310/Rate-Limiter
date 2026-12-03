import httpx
import pytest
import redis.asyncio as redis

from app.main import create_app
from ratelimiter import RateLimiter


@pytest.fixture
async def client(limiter):
    app = create_app(limiter)
    app.state.rate_limiter = limiter  # lifespan doesn't run under ASGITransport
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_headers_on_allowed_request(client):
    resp = await client.get("/api/fixed")
    assert resp.status_code == 200
    assert resp.headers["RateLimit-Limit"] == "10"
    assert resp.headers["RateLimit-Remaining"] == "9"
    assert int(resp.headers["RateLimit-Reset"]) > 0


async def test_429_with_retry_after(client):
    for _ in range(10):
        assert (await client.get("/api/sliding")).status_code == 200
    resp = await client.get("/api/sliding")
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1
    assert resp.headers["RateLimit-Remaining"] == "0"


async def test_routes_have_separate_budgets(client):
    for _ in range(10):
        await client.get("/api/fixed")
    assert (await client.get("/api/fixed")).status_code == 429
    assert (await client.get("/api/sliding")).status_code == 200


async def test_api_key_required_and_isolated(client):
    assert (await client.get("/api/key")).status_code == 401
    a = await client.get("/api/key", headers={"X-API-Key": "alice"})
    b = await client.get("/api/key", headers={"X-API-Key": "bob"})
    assert a.headers["RateLimit-Remaining"] == b.headers["RateLimit-Remaining"] == "49"


async def test_raw_api_key_not_stored_in_redis(client, r):
    await client.get("/api/key", headers={"X-API-Key": "super-secret"})
    keys = await r.keys("*")
    assert keys and not any("super-secret" in k for k in keys)


async def test_limit_by_user(client):
    assert (await client.get("/api/me")).status_code == 401
    resp = await client.get("/api/me", headers={"Authorization": "Bearer u1"})
    assert resp.status_code == 200 and resp.json()["user"] == "u1"
    assert resp.headers["RateLimit-Remaining"] == "19"


async def test_fail_open_api_still_serves():
    down = redis.from_url("redis://127.0.0.1:6390/0", socket_connect_timeout=0.2)
    app = create_app()
    app.state.rate_limiter = RateLimiter(down, timeout=0.3, fail_open=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/fixed")).status_code == 200
    await down.aclose()


async def test_fail_closed_api_rejects():
    down = redis.from_url("redis://127.0.0.1:6390/0", socket_connect_timeout=0.2)
    app = create_app()
    app.state.rate_limiter = RateLimiter(down, timeout=0.3, fail_open=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.get("/api/fixed")
    assert resp.status_code == 429 and "Retry-After" in resp.headers
    await down.aclose()
