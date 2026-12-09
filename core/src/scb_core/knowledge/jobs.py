"""Redis-backed queue for knowledge ingestion jobs.

A job is just a source id. The queue is a small reliable list pattern:

- ``pending``    list of ids waiting to run (a set next to it stops duplicates)
- ``processing`` sorted set of claimed ids, scored by when the claim expires
- ``attempts``   how many times a job has been tried and lost or retried
- ``dead``       ids given up on after too many attempts

A claim that is not acknowledged or extended before its deadline (for example
because the worker crashed) is handed to the next worker that claims, up to
``max_attempts`` times.
"""

from __future__ import annotations

import uuid
from typing import ClassVar

from redis.asyncio.client import Redis
from sqlalchemy import text, update

from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.db.enums import SourceStatus
from scb_core.db.models import KnowledgeSource
from scb_core.redis_store import RedisStore


class IngestionQueue:
    """Queue plus the small amount of database bookkeeping around it."""

    VISIBILITY_S: ClassVar[int] = 300
    MAX_ATTEMPTS: ClassVar[int] = 3
    DEAD_ERROR: ClassVar[str] = (
        "Ingestion kept failing and was stopped. The file may be too large or damaged."
    )

    _ENQUEUE = """
    if redis.call('SADD', KEYS[2], ARGV[1]) == 1 then
        redis.call('LPUSH', KEYS[1], ARGV[1])
        return 1
    end
    return 0
    """

    # Returns {claimed id or '', dead id, dead id, ...}.
    _CLAIM = """
    local dead = {}
    local expired = redis.call('ZRANGEBYSCORE', KEYS[3], '-inf', ARGV[1])
    for _, id in ipairs(expired) do
        redis.call('ZREM', KEYS[3], id)
        local tries = redis.call('HINCRBY', KEYS[4], id, 1)
        if tries >= tonumber(ARGV[3]) then
            redis.call('HDEL', KEYS[4], id)
            redis.call('LPUSH', KEYS[5], id)
            table.insert(dead, id)
        elseif redis.call('SADD', KEYS[2], id) == 1 then
            redis.call('LPUSH', KEYS[1], id)
        end
    end
    local claimed = redis.call('RPOP', KEYS[1])
    local result = {''}
    if claimed then
        redis.call('SREM', KEYS[2], claimed)
        redis.call('ZADD', KEYS[3], tonumber(ARGV[1]) + tonumber(ARGV[2]), claimed)
        result[1] = claimed
    end
    for _, id in ipairs(dead) do table.insert(result, id) end
    return result
    """

    # Returns 1 when requeued, 0 when it ran out of attempts and was set aside.
    _RETRY = """
    redis.call('ZREM', KEYS[3], ARGV[1])
    local tries = redis.call('HINCRBY', KEYS[4], ARGV[1], 1)
    if tries >= tonumber(ARGV[2]) then
        redis.call('HDEL', KEYS[4], ARGV[1])
        redis.call('LPUSH', KEYS[5], ARGV[1])
        return 0
    end
    if redis.call('SADD', KEYS[2], ARGV[1]) == 1 then
        redis.call('LPUSH', KEYS[1], ARGV[1])
    end
    return 1
    """

    _ACK = """
    redis.call('ZREM', KEYS[3], ARGV[1])
    redis.call('HDEL', KEYS[4], ARGV[1])
    return 1
    """

    def __init__(
        self,
        redis_store: RedisStore,
        database: Database,
        clock: Clock | None = None,
        visibility_s: int | None = None,
        max_attempts: int | None = None,
    ) -> None:
        self._redis: Redis = redis_store.client
        self._database = database
        self._clock = clock or Clock()
        self._visibility_s = visibility_s or self.VISIBILITY_S
        self._max_attempts = max_attempts or self.MAX_ATTEMPTS
        self._keys = [
            redis_store.key("ingest", name)
            for name in ("pending", "queued", "processing", "attempts", "dead")
        ]
        self._enqueue = self._redis.register_script(self._ENQUEUE)
        self._claim = self._redis.register_script(self._CLAIM)
        self._retry = self._redis.register_script(self._RETRY)
        self._ack = self._redis.register_script(self._ACK)

    # Producers

    async def enqueue_source(self, source_id: uuid.UUID) -> None:
        """Mark the source queued and add it to the queue (once, however often it is called)."""
        async with self._database.session() as session:
            result = await session.execute(
                update(KnowledgeSource)
                .where(KnowledgeSource.id == source_id)
                .values(status=SourceStatus.QUEUED, error=None)
                .returning(KnowledgeSource.id)
            )
            found = result.scalar_one_or_none()
            await session.commit()
        if found is None:
            raise LookupError("unknown knowledge source")
        await self._enqueue(keys=self._keys[:2], args=[str(source_id)])

    async def enqueue_recrawl_due(self) -> int:
        """Queue URL and crawl sources whose re-crawl interval has passed. Returns how many."""
        async with self._database.session() as session:
            rows = await session.execute(
                text(
                    """
                    SELECT id FROM knowledge_sources
                    WHERE kind IN ('url', 'crawl')
                      AND status IN ('ready', 'needs_review', 'failed')
                      AND coalesce(last_ingested_at, updated_at)
                          + (CASE WHEN settings->>'recrawl_every_hours' ~ '^[1-9][0-9]{0,4}$'
                                  THEN (settings->>'recrawl_every_hours')::int ELSE NULL END)
                            * interval '1 hour' <= :now
                    """
                ),
                {"now": self._clock.now()},
            )
            ids = [row[0] for row in rows]
        for source_id in ids:
            await self.enqueue_source(source_id)
        return len(ids)

    # Consumers

    async def claim(self) -> uuid.UUID | None:
        """Take the next job, recovering expired claims first. None when the queue is empty."""
        reply = await self._claim(
            keys=self._keys,
            args=[self._now(), self._visibility_s, self._max_attempts],
        )
        claimed, dead = reply[0], reply[1:]
        for dead_id in dead:
            await self._mark_failed(uuid.UUID(dead_id))
        return uuid.UUID(claimed) if claimed else None

    async def extend(self, source_id: uuid.UUID) -> bool:
        """Push the claim deadline out while a long job is still running."""
        deadline = self._now() + self._visibility_s
        changed = await self._redis.zadd(
            self._keys[2], {str(source_id): deadline}, xx=True, ch=True
        )
        return bool(changed)

    async def ack(self, source_id: uuid.UUID) -> None:
        """The job is finished (done or permanently failed)."""
        await self._ack(keys=self._keys, args=[str(source_id)])

    async def retry(self, source_id: uuid.UUID) -> bool:
        """Put the job back. False means it was out of attempts and its source is now failed."""
        requeued = await self._retry(keys=self._keys, args=[str(source_id), self._max_attempts])
        if not requeued:
            await self._mark_failed(source_id)
        return bool(requeued)

    async def stats(self) -> dict[str, int]:
        pending, processing, dead = (
            await self._redis.llen(self._keys[0]),
            await self._redis.zcard(self._keys[2]),
            await self._redis.llen(self._keys[4]),
        )
        return {"pending": pending, "processing": processing, "dead": dead}

    # Internals

    def _now(self) -> int:
        return int(self._clock.now().timestamp())

    async def _mark_failed(self, source_id: uuid.UUID) -> None:
        async with self._database.session() as session:
            await session.execute(
                update(KnowledgeSource)
                .where(KnowledgeSource.id == source_id)
                .values(status=SourceStatus.FAILED, error=self.DEAD_ERROR)
            )
            await session.commit()
