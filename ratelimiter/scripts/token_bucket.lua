-- Token bucket with lazy refill.
--
-- KEYS[1] = hash: { tokens = float, ts = last update (ms) }
-- ARGV[1] = capacity (max burst)
-- ARGV[2] = refill rate in tokens per ms
--
-- Returns { allowed (0/1), remaining, retry_after_ms, reset_after_ms }
--   reset_after_ms = time until the bucket is full again

local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])

-- Redis TIME: replicas with skewed clocks would otherwise compute wrong refills.
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local data = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil or ts == nil then
  -- No key = bucket was full (or expired because it refilled completely).
  tokens = capacity
  ts = now
end

-- Lazy refill: no background job, just "how much time passed since last time?"
-- max(0, ...) guards against time going backwards (e.g. after a Redis failover).
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate)

local allowed = 0
local retry_after = 0
if tokens >= 1 then
  tokens = tokens - 1
  allowed = 1
else
  retry_after = math.ceil((1 - tokens) / rate)
end

redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)

-- After this long the bucket is full again, and a missing key means "full".
-- So the key can safely expire then: bounded memory with no loss of correctness.
local full_after = math.ceil((capacity - tokens) / rate)
redis.call('PEXPIRE', KEYS[1], math.max(full_after, 1))

return { allowed, math.floor(tokens), retry_after, full_after }
