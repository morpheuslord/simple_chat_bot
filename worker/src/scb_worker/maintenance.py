"""Scheduled housekeeping: retention cleanup, heartbeat and the task scheduler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.redis_store import RedisStore
from sqlalchemy import text

log = logging.getLogger(__name__)


class RetentionCleaner:
    """Deletes old request logs and their usage rows.

    Requests that active bans point to as evidence are kept, so a ban's
    evidence never disappears while the ban is in force.
    """

    BATCH = 5000

    def __init__(self, database: Database, clock: Clock, retention_days: int) -> None:
        self._database = database
        self._clock = clock
        self._retention = timedelta(days=retention_days)

    async def run(self) -> int:
        """Delete everything past retention. Returns the number of requests removed."""
        now = self._clock.now()
        params = {"cutoff": now - self._retention, "now": now, "batch": self.BATCH}
        total = 0
        while True:
            async with self._database.session() as session:
                result = await session.execute(
                    text(
                        """
                        WITH doomed AS (
                            SELECT r.id FROM requests r
                            WHERE r.at < :cutoff
                              AND NOT EXISTS (
                                SELECT 1 FROM bans b
                                WHERE b.lifted_at IS NULL
                                  AND (b.ends_at IS NULL OR b.ends_at > :now)
                                  AND r.id = ANY(b.evidence_request_ids))
                            ORDER BY r.id LIMIT :batch
                        ),
                        usage AS (
                            DELETE FROM stage_usage WHERE request_id IN (SELECT id FROM doomed)
                        )
                        DELETE FROM requests WHERE id IN (SELECT id FROM doomed)
                        """
                    ),
                    params,
                )
                await session.commit()
            removed = int(result.rowcount)  # type: ignore[attr-defined]
            total += removed
            if removed < self.BATCH:
                return total


class Heartbeat:
    """A Redis key the running worker refreshes, so a health check can tell it is alive."""

    TTL_S = 60
    INTERVAL_S = 15

    def __init__(self, redis_store: RedisStore, clock: Clock) -> None:
        self._redis = redis_store
        self._clock = clock
        self._key = redis_store.key("worker", "heartbeat")

    async def beat(self) -> None:
        await self._redis.client.set(self._key, self._clock.now().isoformat(), ex=self.TTL_S)

    async def is_alive(self) -> bool:
        return bool(await self._redis.client.exists(self._key))


class ScheduledTask:
    """Runs an async action every `interval_s` seconds.

    A Redis lock keeps several workers from running the same task at once.
    """

    def __init__(
        self,
        name: str,
        interval_s: float,
        action: Callable[[], Awaitable[object]],
        redis_store: RedisStore,
    ) -> None:
        self.name = name
        self._interval_s = interval_s
        self._action = action
        self._redis = redis_store
        self._lock_key = redis_store.key("worker", "lock", name)

    async def run_once(self) -> bool:
        """Run the action if no one else did within the interval. True when it ran."""
        ttl = max(int(self._interval_s * 0.9), 1)
        if not await self._redis.client.set(self._lock_key, "1", nx=True, ex=ttl):
            return False
        try:
            await self._action()
        except Exception:
            log.exception("scheduled task %s failed", self.name)
        return True

    async def loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            with contextlib.suppress(Exception):
                await self.run_once()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self._interval_s)
