"""Per-network abuse scores with exponential decay."""

from __future__ import annotations

from scb_core.clock import Clock
from scb_core.redis_store import RedisStore


class ScoreKeeper:
    """Keeps one decaying score per hashed network in Redis.

    The score halves every ``half_life_s`` seconds. Adding points happens in a
    Lua script so concurrent requests never lose an update. Time is passed in
    from the injected clock rather than read inside Redis.
    """

    KEEP_HALF_LIVES = 12
    _ADD = """
local now = tonumber(ARGV[1])
local half_life = tonumber(ARGV[2])
local points = tonumber(ARGV[3])
local value = tonumber(redis.call('HGET', KEYS[1], 'v') or '0')
local stamp = tonumber(redis.call('HGET', KEYS[1], 't') or ARGV[1])
local elapsed = now - stamp
if elapsed < 0 then elapsed = 0 end
local decayed = value * (0.5 ^ (elapsed / half_life))
local added = points
local cap = tonumber(ARGV[5])
if cap ~= nil then
  local room = cap - decayed
  if room < 0 then room = 0 end
  if added > room then added = room end
end
local score = decayed + added
if score < 0.001 then score = 0 end
redis.call('HSET', KEYS[1], 'v', string.format('%.6f', score), 't', ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[4])
return {string.format('%.6f', score), string.format('%.6f', added)}
"""

    DEFAULT_HALF_LIFE_S = 3600

    def __init__(self, store: RedisStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._script = store.client.register_script(self._ADD)

    async def add(
        self, ip_hash: str, points: float, half_life_s: int = DEFAULT_HALF_LIFE_S
    ) -> float:
        """Add points (after decaying what is there) and return the new score."""
        score, _ = await self.add_capped(ip_hash, points, None, half_life_s)
        return score

    async def add_capped(
        self,
        ip_hash: str,
        points: float,
        cap: float | None,
        half_life_s: int = DEFAULT_HALF_LIFE_S,
    ) -> tuple[float, float]:
        """Add points without taking the score above ``cap`` (None: no cap).

        Returns ``(new score, points actually added)``. A score already at or
        over the cap stays where it is and nothing is added. Decay, cap and
        add happen in one atomic step, so concurrent requests cannot overshoot.
        """
        if points < 0 or half_life_s <= 0:
            raise ValueError("points cannot be negative and half-life must be positive")
        if cap is not None and cap < 0:
            raise ValueError("the cap cannot be negative")
        args: list[str | int | float] = [
            repr(self._clock.now().timestamp()),
            half_life_s,
            repr(float(points)),
            half_life_s * self.KEEP_HALF_LIVES,
            "" if cap is None else repr(float(cap)),
        ]
        score, added = await self._script(keys=[self._key(ip_hash)], args=args)
        return float(score), float(added)

    async def current(self, ip_hash: str, half_life_s: int = DEFAULT_HALF_LIFE_S) -> float:
        """Decayed score right now, without changing anything."""
        if half_life_s <= 0:
            raise ValueError("half-life must be positive")
        raw = await self._store.client.hmget(self._key(ip_hash), ["v", "t"])
        if raw[0] is None or raw[1] is None:
            return 0.0
        elapsed = max(0.0, self._clock.now().timestamp() - float(raw[1]))
        score = float(raw[0]) * 0.5 ** (elapsed / half_life_s)
        return score if score >= 0.001 else 0.0

    async def clear(self, ip_hash: str) -> None:
        """Forget a score (used when an admin lifts a ban)."""
        await self._store.client.delete(self._key(ip_hash))

    def _key(self, ip_hash: str) -> str:
        return self._store.key("score", ip_hash)
