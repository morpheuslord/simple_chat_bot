"""Fixed-window rate limits kept in Redis."""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict

from scb_core.clock import Clock
from scb_core.redis_store import RedisStore


class RateDecision(BaseModel):
    """Result of counting one hit against a limit."""

    model_config = ConfigDict(frozen=True)

    allowed: bool
    count: int
    limit: int
    retry_after_s: int


class RateLimiter:
    """Counts hits per (kind, subject) in fixed windows.

    The window index comes from the injected clock, so tests can move time;
    Redis TTLs only clean up old windows.
    """

    _INCREMENT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""

    def __init__(self, store: RedisStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._script = store.client.register_script(self._INCREMENT)

    async def hit(self, kind: str, subject: str, limit: int, window_s: int) -> RateDecision:
        """Count one hit and say whether it is within ``limit`` per ``window_s``."""
        if limit < 1 or window_s < 1:
            raise ValueError("limit and window must be positive")
        now = self._clock.now().timestamp()
        window = math.floor(now / window_s)
        key = self._store.key("rate", kind, subject, str(window))
        count = int(await self._script(keys=[key], args=[window_s + 1]))
        retry_after = max(1, math.ceil((window + 1) * window_s - now))
        return RateDecision(
            allowed=count <= limit,
            count=count,
            limit=limit,
            retry_after_s=retry_after,
        )
