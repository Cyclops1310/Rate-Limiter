# CLAUDE.md — Distributed Rate Limiter (2-week plan)

## Who I am
Shivansh, final-year CS student. Strong at DSA, intermediate at Python/backend.
I must finish this in 14 days AND be able to defend every core line in interviews.

## How to work with me
- Split of work (changed 2026-11-25):
  - YOU write ALL the code: boilerplate AND core (Lua scripts, limiter class,
    middleware/dependency, fail-open/closed handling).
  - I learn the theory: before each day's code, teach me the concepts behind it
    with small numeric examples, then quiz me.
- At the end, walk me through the architecture and the core code line by line so
  I can defend it in interviews.
- Comment the core code with the "why" (atomicity, TTL choice, clock source), not just the "what".
- End of each day: ask me 2 interview questions about that day's work and grade honestly.
- Keep dependencies lean. Justify any new package.
- Git: no Co-Authored-By or other AI attribution lines in commit messages or PR descriptions.
- Keep me on schedule: if a day is running over, tell me what to cut.

## Project goal
A Redis-backed rate limiter that stays correct across multiple app instances,
packaged as a FastAPI dependency/middleware, deployed live, with a benchmark
and a concurrency-correctness test.

## Stack
Python 3.12, FastAPI, redis-py (asyncio), pytest, Docker Compose, nginx, k6.
Tests run against a real Redis in Docker (no fakeredis — its Lua support is incomplete).

## Architecture rules
- Each algorithm is ONE atomic Lua script, loaded once and called via EVALSHA
  (fall back to EVAL on NOSCRIPT).
- Use Redis `TIME` inside scripts, never app-server clocks (clock skew).
- Every key has a TTL. No unbounded memory growth.
- Redis failure behaviour is configurable: fail-open or fail-closed, with a short timeout.
- Responses: 429 + `Retry-After`, plus `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset`.

## Schedule (14 days)

### Week 1 — Core limiter
- [ ] Day 1: Concepts + quiz (fixed window, sliding window counter, token bucket,
      GET-then-INCR race, why Lua, Redis TIME). Repo skeleton: Compose with Redis, pytest.
- [ ] Day 2: Fixed window in Lua + tests (allows up to limit, blocks after, resets, TTL set).
- [ ] Day 3: Sliding window counter in Lua + tests (including the window-boundary burst case).
- [ ] Day 4: Token bucket in Lua + tests (refill rate, burst capacity, TTL).
- [ ] Day 5: Python `RateLimiter` class: script loading, EVALSHA/NOSCRIPT, async API,
      timeout + fail-open/closed. Tests with Redis stopped.
- [ ] Day 6: FastAPI dependency `Depends(limit("100/minute", key=...))` with keys by
      IP / API key / user. 429 + standard headers. Demo API with 2–3 routes.
- [ ] Day 7: Buffer / catch-up. Ask me the week-1 interview questions (5 of them).

### Week 2 — Prove it, ship it
- [ ] Day 8: Compose with 3 API replicas behind nginx sharing one Redis.
- [ ] Day 9: Concurrency test: N parallel clients across all replicas → assert
      allowed count == limit exactly (no over-admission). Show the naive
      GET-then-INCR version failing the same test, as a contrast.
- [ ] Day 10: k6 benchmark: throughput, plus limiter overhead (p50/p99 with vs without
      the limiter). Record exact test conditions.
- [ ] Day 11: Deploy live (free tier + managed Redis). Public demo endpoint.
- [ ] Day 12: README design doc: architecture diagram, algorithm trade-off table,
      why Lua, clock skew, memory per key, failure modes, benchmark table.
- [ ] Day 13: GitHub Actions CI (tests on push), cleanup, demo GIF.
- [ ] Day 14: Resume bullets with real numbers + a 10-question mock interview on this project.

## Out of scope (only if ahead of schedule)
Standalone `/v1/check` HTTP service, Prometheus metrics, YAML rule config, PyPI package.

## Definition of done (per day)
Tests pass, committed and pushed, and I can explain the day's concepts without notes.