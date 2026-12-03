-- Sliding window counter (weighted previous window).
--
-- KEYS[1] = hash: { idx = current window index, curr = count in it, prev = count in idx-1 }
-- ARGV[1] = limit
-- ARGV[2] = window length in ms
--
-- estimate = prev * (window - elapsed) / window + curr
-- allow if estimate + 1 <= limit
--
-- Returns { allowed (0/1), remaining, retry_after_ms, reset_after_ms }

local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])

-- Redis TIME: one clock for all replicas (no clock skew between app servers).
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local idx = math.floor(now / window)
local elapsed = now - idx * window
local reset_after = window - elapsed

-- Roll the stored state forward to the current window.
local data = redis.call('HMGET', KEYS[1], 'idx', 'curr', 'prev')
local stored = tonumber(data[1])
local curr, prev = 0, 0
if stored == idx then
  curr = tonumber(data[2])
  prev = tonumber(data[3])
elseif stored == idx - 1 then
  prev = tonumber(data[2])   -- last window's "curr" is now our "prev"
end
-- Anything older than idx-1 contributes nothing.

local weight = (window - elapsed) / window
local estimate = prev * weight + curr

if estimate + 1 > limit then
  -- How long until estimate + 1 <= limit?
  local wait
  if curr + 1 <= limit then
    -- Blocked only by the previous window's weight (so prev > 0).
    -- Solve prev * (window - e) / window + curr + 1 <= limit for e.
    local target = window * (1 - (limit - curr - 1) / prev)
    wait = target - elapsed
  else
    -- Current window is full: wait for the next one, where curr becomes prev.
    local target = window * (1 - (limit - 1) / curr)
    wait = reset_after + math.max(0, target)
  end
  -- Rejected requests write nothing.
  return { 0, 0, math.ceil(math.max(wait, 1)), reset_after }
end

curr = curr + 1
redis.call('HSET', KEYS[1], 'idx', idx, 'curr', curr, 'prev', prev)
-- This hash is still needed during the NEXT window (as "prev"),
-- so it can expire at the end of window idx+1, and not before.
redis.call('PEXPIREAT', KEYS[1], (idx + 2) * window)

local remaining = math.floor(limit - (estimate + 1))
return { 1, remaining, 0, reset_after }
