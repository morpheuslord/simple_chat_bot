"""Recent ban evidence and good replies per hashed network, kept in Redis."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError

from scb_core.abuse.events import BanSignal

if TYPE_CHECKING:
    from scb_core.clock import Clock
    from scb_core.redis_store import RedisStore

__all__ = ["SignalLog"]


class SignalLog:
    """What each network did lately, as evidence for (or against) a ban.

    ``push``/``recent`` keep the last ``KEEP`` scored signals per network in a
    Redis list; anything older than the window asked for is ignored on read.
    ``add_good``/``good_replies`` count normal answered replies over the last
    ``GOOD_WINDOW`` so regular visitors earn trust credit. Time always comes
    from the injected clock; Redis expiry only cleans up.
    """

    KEEP = 50
    KEEP_GOOD = 1000
    GOOD_WINDOW = timedelta(hours=24)

    def __init__(self, store: RedisStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def push(self, ip_hash: str, signal: BanSignal, window_s: int) -> None:
        """Remember one signal; the list keeps the newest ``KEEP`` entries."""
        if window_s <= 0:
            raise ValueError("the signal window must be positive")
        key = self._signals_key(ip_hash)
        pipe = self._store.client.pipeline(transaction=True)
        pipe.rpush(key, signal.model_dump_json())
        pipe.ltrim(key, -self.KEEP, -1)
        pipe.expire(key, window_s)
        await pipe.execute()

    async def recent(self, ip_hash: str, window_s: int) -> list[BanSignal]:
        """Signals from the last ``window_s`` seconds, oldest first."""
        if window_s <= 0:
            raise ValueError("the signal window must be positive")
        since = self._clock.now() - timedelta(seconds=window_s)
        raw = await self._store.client.lrange(self._signals_key(ip_hash), 0, -1)
        found: list[BanSignal] = []
        for item in raw:
            try:
                signal = BanSignal.model_validate_json(item)
            except ValidationError:
                continue
            if signal.at >= since:
                found.append(signal)
        return sorted(found, key=lambda signal: signal.at)

    async def clear(self, ip_hash: str) -> None:
        """Forget the signals (not the good replies) of a network."""
        await self._store.client.delete(self._signals_key(ip_hash))

    async def add_good(self, ip_hash: str) -> None:
        """Count one normal answered reply."""
        now = self._clock.now().timestamp()
        window = int(self.GOOD_WINDOW.total_seconds())
        key = self._good_key(ip_hash)
        pipe = self._store.client.pipeline(transaction=True)
        pipe.zremrangebyscore(key, "-inf", f"({now - window!r}")
        pipe.zadd(key, {f"{now!r}:{uuid4().hex}": now})
        pipe.zremrangebyrank(key, 0, -(self.KEEP_GOOD + 1))
        pipe.expire(key, window)
        await pipe.execute()

    async def good_replies(self, ip_hash: str) -> int:
        """Normal answered replies in the last 24 hours."""
        now = self._clock.now().timestamp()
        since = now - self.GOOD_WINDOW.total_seconds()
        return int(await self._store.client.zcount(self._good_key(ip_hash), since, "+inf"))

    def _signals_key(self, ip_hash: str) -> str:
        return self._store.key("signals", ip_hash)

    def _good_key(self, ip_hash: str) -> str:
        return self._store.key("good_replies", ip_hash)
