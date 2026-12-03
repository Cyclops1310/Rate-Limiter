async def test_redis_ping(r):
    assert await r.ping() is True


async def test_lua_can_read_redis_time(r):
    # Every limiter script will rely on this: Redis TIME from inside Lua.
    seconds, micros = await r.eval("return redis.call('TIME')", 0)
    assert int(seconds) > 1_700_000_000
    assert 0 <= int(micros) < 1_000_000


async def test_keys_get_ttl(r):
    await r.set("k", 1, ex=60)
    assert 0 < await r.ttl("k") <= 60
