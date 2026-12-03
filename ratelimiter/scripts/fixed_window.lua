-- Fixed window counter.
--
-- KEYS[1] = hash for this identity: { w = window start (ms), c = count }
-- ARGV[1] = limit (max requests per window)
-- ARGV[2] = window length in ms
--
-- Returns { allowed (0/1), remaining, retry_after_ms, reset_after_ms }
--
-- Why a hash with the window start stored inside, instead of one key per window?
--   Correctness must not depend on the exact millisecond Redis expires a key.
--   We compare the stored window start with the current one; the TTL is only
--   there to free memory.

local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])

-- Redis TIME, not the app server's clock: every replica sees the same "now".
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local window_start = now - (now % window)
local window_end = window_start + window
local reset_after = window_end - now

local data = redis.call('HMGET', KEYS[1], 'w', 'c')
local count = 0
if tonumber(data[1]) == window_start then
  count = tonumber(data[2])
end

if count >= limit then
  -- Rejected requests do not increment: the counter never exceeds the limit.
  return { 0, 0, reset_after, reset_after }
end

count = count + 1
redis.call('HSET', KEYS[1], 'w', window_start, 'c', count)
-- The key is useless once its window ends, so expire it exactly then.
redis.call('PEXPIREAT', KEYS[1], window_end)

return { 1, limit - count, 0, reset_after }
