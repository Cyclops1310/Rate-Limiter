# Distributed Rate Limiter

A Redis-backed rate limiter that stays **exactly correct across multiple app
instances**, packaged as a FastAPI dependency:

```python
@app.get("/api/items")
async def items(rl = Depends(limit("100/minute", key=by_api_key))):
    ...
```

- 3 algorithms (fixed window, sliding window counter, token bucket), each **one atomic Lua script**
- Proven correct under concurrency: 400 parallel requests through nginx → 3 replicas → **exactly 50 admitted** (limit 50); a naive GET-then-INCR version admits 52–54 under the same test
- Redis `TIME` as the single clock, TTL on every key (120–136 bytes per key)
- Configurable fail-open / fail-closed with a short timeout
- Standard `429` + `Retry-After` + `RateLimit-*` headers

## Architecture

```mermaid
flowchart TD
    C[Clients / k6] --> N[nginx<br/>round-robin]
    N --> A1[API replica 1<br/>FastAPI + limiter]
    N --> A2[API replica 2<br/>FastAPI + limiter]
    N --> A3[API replica 3<br/>FastAPI + limiter]
    A1 -->|EVALSHA| R[(Redis<br/>Lua scripts + TIME)]
    A2 -->|EVALSHA| R
    A3 -->|EVALSHA| R
```

One request:
1. nginx forwards it to a replica, overwriting `X-Forwarded-For` with the real client IP.
2. The `limit(...)` dependency builds a key: `rl:<algorithm>:<route>:<identity>`.
3. `RateLimiter.hit()` sends `EVALSHA <sha> 1 <key> <args>` (one round trip).
4. The script reads state, reads `TIME`, decides, writes state and TTL, **as one atomic step**.
5. Allowed → route runs, `RateLimit-*` headers added. Rejected → `429` + `Retry-After`.

| File | Role |
|---|---|
| [ratelimiter/scripts/*.lua](ratelimiter/scripts) | The three algorithms |
| [ratelimiter/limiter.py](ratelimiter/limiter.py) | Script loading, EVALSHA → EVAL on NOSCRIPT, timeout, fail mode |
| [ratelimiter/dependency.py](ratelimiter/dependency.py) | FastAPI `limit()`, key functions, headers |
| [ratelimiter/naive.py](ratelimiter/naive.py) | Deliberately broken GET-then-INCR limiter (contrast only) |
| [app/main.py](app/main.py) | Demo API |

## Algorithms

| | Fixed window | Sliding window counter | Token bucket |
|---|---|---|---|
| State per key | window start + count | window idx + 2 counts | tokens + last timestamp |
| Memory per key (measured) | 120 B | 128 B | 136 B |
| Boundary burst | **up to 2× limit** | mostly prevented | n/a (burst = capacity, by design) |
| Accuracy | exact per window | approximation (assumes uniform previous window) | exact |
| Allows bursts | at window edges (unintended) | no | yes, up to capacity (intended) |
| TTL | until window end | until end of *next* window (still needed as "prev") | until bucket is full again |
| Best for | simple quotas, cheap | general API limits (default here) | bursty clients, smooth average rate |

Memory measured with `MEMORY USAGE` on Redis 7.4 (listpack-encoded hashes, key names included).
1M active keys ≈ 120–140 MB, plus Redis' per-key expiry bookkeeping.

## Design decisions

**Why Lua.** The naive limiter does `GET` → compare → `INCR`. Two replicas can both read
`limit-1` and both admit. `INCR`-then-check fixes counting, but `INCR` + `EXPIRE` is still two
commands (a crash between them leaves a key that never expires), and sliding window / token bucket
need read → compute → conditional write, which `MULTI/EXEC` can't do (no reads mid-transaction;
`WATCH` retries collapse under contention). A Lua script runs atomically: no other command runs
in between.

**Why Redis `TIME`.** Each replica has its own clock, and they drift. With app clocks, a replica
2 s fast would think a new window started (fixed/sliding) or that 2 s of tokens refilled (token bucket).
`redis.call('TIME')` gives every replica the same "now".

**Why the window start is stored in the hash.** Fixed window does not rely on the key expiring at the
exact millisecond. It compares the stored window start with the current one; TTL only frees memory.

**Rejected requests write nothing** (fixed/sliding), so counters never exceed the limit and rejected
traffic does not extend TTLs.

**EVALSHA with NOSCRIPT fallback.** The SHA1 is computed locally; normal calls send 40 chars instead of the
script. After a Redis restart / `SCRIPT FLUSH`, `NOSCRIPT` triggers one `EVAL`, which re-caches it.

**Secrets are hashed.** `by_api_key` stores `sha256(key)[:16]`, never the raw key, in Redis key names.

**Bounded connection pool.** Each replica uses a `BlockingConnectionPool` (32 connections). Without it, a
burst opened ~100 connections per replica at once and some requests timed out.

## Failure modes

| Situation | Behaviour |
|---|---|
| Redis down / unreachable | `RATE_LIMIT_FAIL_MODE=open` → allow (header `X-RateLimit-Degraded: true`); `closed` → `429`, `Retry-After: 1` |
| Redis slow | `asyncio.timeout(RATE_LIMIT_TIMEOUT_MS)` (code default 100 ms; 250 ms in the local compose stack, where Docker Desktop's VM made first calls after a rebuild exceed 100 ms), then fail mode decides. Tested with `CLIENT PAUSE` |
| Redis restarted (script cache empty) | `NOSCRIPT` → `EVAL` fallback, transparent |
| Redis comes back | next request reconnects; tested |
| Clock skew between replicas | irrelevant: only Redis' clock is used |
| Time goes backwards (failover) | token bucket clamps elapsed to ≥ 0 |
| App overloaded | the timeout also counts event-loop queueing → fail-open admits requests (see benchmark) |
| Client spoofs `X-Forwarded-For` | nginx overwrites it with `$remote_addr` |

Fail-open trades strictness for availability: during an outage, limits are not enforced.
Fail-closed protects the backend but turns a Redis outage into an API outage.

## Correctness tests

`pytest` runs against a real Redis (no fakeredis: its Lua support is incomplete).

- Per algorithm: allows up to limit, blocks after, resets / refills, `Retry-After` is honest, TTL set and bounded
- Window boundary: 10 requests at 85% of a window + 10 at 5% of the next → fixed admits 20, sliding admits ≤ 11
- Concurrency (in-process): 300 parallel hits over 3 separate connection pools → exactly 50 for all 3 algorithms; naive admits 60–89
- Fail-open, fail-closed, timeout (`CLIENT PAUSE`), recovery, NOSCRIPT fallback
- API: headers, 429, per-route budgets, per-API-key, per-user, 401s
- **Cross-replica** ([tests/integration](tests/integration/test_replicas.py)): 400 requests, 100 concurrent, through nginx to 3 replicas

| Cross-replica run | Lua limiter (limit 50) | Naive GET-then-INCR (limit 50) |
|---|---|---|
| 1 | 50 | 52 |
| 2 | 50 | 54 |
| 3 | 50 | 53 |

Every run spread traffic over all 3 replicas (15–20 admitted each) with 0 degraded responses.

## Benchmark

Limiter overhead: `/unlimited` (no Redis) vs `/api/bench` (sliding window, limit high enough to admit
everything), same stack, k6 run **inside** the compose network. Script: [bench/overhead.js](bench/overhead.js).

**Conditions:** laptop, Intel i5-1235U, Windows 11 + Docker Desktop (WSL2 VM, 12 vCPU, 3.9 GB);
nginx + 3 replicas (1 uvicorn worker each) + Redis 7.4 + k6 0.54 all in the same VM; one hot key
(all VUs share one IP); 20 s per scenario; single run each.

| Load | Scenario | Throughput | p50 | p95 | p99 |
|---|---|---|---|---|---|
| 1 VU | no limiter | 238 req/s | 3.35 ms | 7.31 ms | 9.27 ms |
| 1 VU | limiter | 153 req/s | 5.48 ms | 11.18 ms | 14.34 ms |
| 10 VUs | no limiter | 1,506 req/s | 4.89 ms | 15.14 ms | 25.06 ms |
| 10 VUs | limiter | 850 req/s | 9.43 ms | 24.94 ms | 37.14 ms |

**Limiter overhead: +2.1 ms p50 / +5.1 ms p99 unloaded.** Everything shares one laptop VM, so absolute
numbers are pessimistic; the comparison is what matters.

**Overload (50 VUs, 30 s):** ~1,880 req/s baseline vs ~940 req/s limited, and **14% of limited requests
were degraded**: the 100 ms timeout fired while requests were queued in a saturated event loop, and
fail-open let them through. Takeaway: under overload, the timeout must be sized against loop latency,
or use fail-closed / more workers. That's a real trade-off this benchmark surfaced.

Reproduce:
```bash
docker compose up -d --build --wait
docker run --rm -i --network ratelimiter_default -e BASE_URL=http://nginx -e VUS=10 \
  -e DURATION=20s -e LIMITED_START=25s grafana/k6:0.54.0 run - < bench/overhead.js
```

## Run it

```bash
# unit + concurrency tests (needs only Redis)
docker compose up -d --wait redis
pip install -e ".[dev]"
pytest -q

# full stack: nginx on :8080 -> 3 replicas -> Redis
docker compose up -d --build --wait
curl -i http://localhost:8080/api/sliding
docker compose run --rm tester        # cross-replica correctness test
```

Demo endpoints: `/api/fixed`, `/api/sliding`, `/api/token`, `/api/key` (needs `X-API-Key`),
`/api/me` (needs `Authorization: Bearer <id>`), `/api/naive` (broken on purpose), `/unlimited`.

Config (env): `REDIS_URL`, `RATE_LIMIT_FAIL_MODE` (`open`|`closed`), `RATE_LIMIT_TIMEOUT_MS`,
`REDIS_MAX_CONNECTIONS`.

## Deploy

[render.yaml](render.yaml) is a Render Blueprint that creates two free resources in one region:
the Docker web service and a Render Key Value instance (Valkey 8, Redis-compatible). The API reaches
the store over Render's private network (`ipAllowList: []`, so no public access and no password to copy).

1. On Render: New → Blueprint → select this repo → Apply.
2. Visit `https://<service>.onrender.com/` for the endpoint list.

Free-tier caveats: the web service sleeps after 15 min idle (first request takes ~1 min), and the
Key Value store has 25 MB and no persistence (acceptable: limiter state is short-lived).
`maxmemoryPolicy: volatile-ttl` evicts the keys closest to expiry if memory ever fills.

Note: a single hosted instance behind the platform proxy trusts `X-Forwarded-For` from that proxy; per-IP
limits are only as trustworthy as the proxy's header handling.

## Limitations / next steps

- Single Redis (no Cluster). Each script touches one key, so it is Cluster-compatible, but untested.
- Sliding window is an approximation by design.
- Out of scope: standalone `/v1/check` service, Prometheus metrics, YAML rules, PyPI package.
