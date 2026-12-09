import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import SourceKind, SourceStatus
from scb_core.knowledge.jobs import IngestionQueue
from scb_core.redis_store import RedisStore
from scb_core.testing import BotFactory

from .conftest import SourceFactory


@pytest.fixture
def queue(redis_store: RedisStore, database: Database, clock: FrozenClock) -> IngestionQueue:
    return IngestionQueue(redis_store, database, clock, visibility_s=60, max_attempts=3)


class TestEnqueueAndClaim:
    async def test_enqueue_marks_queued_and_claims_once(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        bot = await bot_factory()
        source = await make_source(bot, status=SourceStatus.FAILED)
        await queue.enqueue_source(source)
        assert (await make_source.status_of(source))[0] is SourceStatus.QUEUED
        assert await queue.claim() == source
        assert await queue.claim() is None

    async def test_enqueue_clears_old_error(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        database: Database,
    ) -> None:
        source = await make_source(await bot_factory(), status=SourceStatus.FAILED)
        async with database.session() as session:
            from scb_core.db.models import KnowledgeSource

            row = await session.get(KnowledgeSource, source)
            assert row is not None
            row.error = "old problem"
            await session.commit()
        await queue.enqueue_source(source)
        assert await make_source.status_of(source) == (SourceStatus.QUEUED, None)

    async def test_duplicate_enqueues_run_once(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        source = await make_source(await bot_factory())
        for _ in range(5):
            await queue.enqueue_source(source)
        assert (await queue.stats())["pending"] == 1

    async def test_unknown_source_is_an_error_and_not_queued(self, queue: IngestionQueue) -> None:
        with pytest.raises(LookupError):
            await queue.enqueue_source(uuid.uuid4())
        assert (await queue.stats())["pending"] == 0

    async def test_fifo_order(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        bot = await bot_factory()
        ids = [await make_source(bot) for _ in range(3)]
        for source in ids:
            await queue.enqueue_source(source)
        assert [await queue.claim() for _ in range(3)] == ids

    async def test_concurrent_claims_never_share_a_job(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        bot = await bot_factory()
        ids = [await make_source(bot) for _ in range(10)]
        for source in ids:
            await queue.enqueue_source(source)
        claimed = await asyncio.gather(*(queue.claim() for _ in range(25)))
        got = [c for c in claimed if c is not None]
        assert sorted(got) == sorted(ids)

    async def test_requeue_while_running_runs_again_later(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        assert await queue.claim() == source
        await queue.enqueue_source(source)  # admin re-ingests while it runs
        await queue.ack(source)
        assert await queue.claim() == source


class TestRecovery:
    async def test_unacked_job_comes_back_after_visibility_timeout(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        assert await queue.claim() == source  # the worker crashes here
        clock.advance(30)
        assert await queue.claim() is None
        clock.advance(31)
        assert await queue.claim() == source

    async def test_extend_keeps_a_long_job_claimed(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        await queue.claim()
        for _ in range(5):
            clock.advance(50)
            assert await queue.extend(source)
            assert await queue.claim() is None

    async def test_extend_after_ack_is_a_no_op(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        await queue.claim()
        await queue.ack(source)
        assert not await queue.extend(source)
        assert (await queue.stats())["processing"] == 0

    async def test_job_that_keeps_crashing_is_set_aside_and_source_failed(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        for _ in range(3):
            assert await queue.claim() == source
            clock.advance(61)
        assert await queue.claim() is None  # third lost claim: dead-lettered
        status, error = await make_source.status_of(source)
        assert status is SourceStatus.FAILED and error == IngestionQueue.DEAD_ERROR
        assert (await queue.stats()) == {"pending": 0, "processing": 0, "dead": 1}

    async def test_retry_requeues_until_attempts_run_out(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        assert await queue.claim() == source
        assert await queue.retry(source) is True
        assert await queue.claim() == source
        assert await queue.retry(source) is True
        assert await queue.claim() == source
        assert await queue.retry(source) is False
        assert (await make_source.status_of(source))[0] is SourceStatus.FAILED
        assert await queue.claim() is None

    async def test_ack_resets_attempts(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        source = await make_source(await bot_factory())
        await queue.enqueue_source(source)
        await queue.claim()
        await queue.retry(source)
        await queue.claim()
        await queue.ack(source)
        await queue.enqueue_source(source)
        await queue.claim()
        assert await queue.retry(source) is True  # a fresh count, not 3


class TestRecrawlDue:
    async def _due(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
        **kwargs: Any,
    ) -> int:
        source = await make_source(await bot_factory(), **kwargs)
        count = await queue.enqueue_recrawl_due()
        if count:
            assert await queue.claim() == source
        return count

    async def test_due_source_is_queued(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        last = clock.now() - timedelta(hours=25)
        count = await self._due(
            queue,
            bot_factory,
            make_source,
            clock,
            settings={"recrawl_every_hours": 24},
            last_ingested_at=last,
        )
        assert count == 1

    async def test_not_yet_due(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        last = clock.now() - timedelta(hours=23)
        assert (
            await self._due(
                queue,
                bot_factory,
                make_source,
                clock,
                settings={"recrawl_every_hours": 24},
                last_ingested_at=last,
            )
            == 0
        )

    async def test_becomes_due_as_time_passes(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        await make_source(
            await bot_factory(),
            settings={"recrawl_every_hours": 1},
            last_ingested_at=clock.now(),
        )
        assert await queue.enqueue_recrawl_due() == 0
        clock.advance(3601)
        assert await queue.enqueue_recrawl_due() == 1

    @pytest.mark.parametrize(
        "schedule",
        [
            {},
            {"recrawl_every_hours": 0},
            {"recrawl_every_hours": None},
            {"recrawl_every_hours": "soon"},
            {"recrawl_every_hours": -5},
            {"recrawl_every_hours": 1.5},
            {"recrawl_every_hours": [1]},
            {"recrawl_every_hours": 10**12},
            {"recrawl_every_hours": True},
        ],
    )
    async def test_missing_or_absurd_schedules_never_run(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
        schedule: dict[str, object],
    ) -> None:
        last = clock.now() - timedelta(days=3650)
        assert (
            await self._due(
                queue, bot_factory, make_source, clock, settings=schedule, last_ingested_at=last
            )
            == 0
        )

    @pytest.mark.parametrize(
        "status", [SourceStatus.QUEUED, SourceStatus.CONVERTING, SourceStatus.EMBEDDING]
    )
    async def test_busy_sources_are_left_alone(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
        status: SourceStatus,
    ) -> None:
        last = clock.now() - timedelta(days=2)
        assert (
            await self._due(
                queue,
                bot_factory,
                make_source,
                clock,
                status=status,
                settings={"recrawl_every_hours": 1},
                last_ingested_at=last,
            )
            == 0
        )

    @pytest.mark.parametrize("status", [SourceStatus.NEEDS_REVIEW, SourceStatus.FAILED])
    async def test_review_and_failed_sources_are_recrawled(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
        status: SourceStatus,
    ) -> None:
        last = clock.now() - timedelta(days=2)
        assert (
            await self._due(
                queue,
                bot_factory,
                make_source,
                clock,
                status=status,
                settings={"recrawl_every_hours": 1},
                last_ingested_at=last,
            )
            == 1
        )

    async def test_files_are_never_recrawled(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        last = clock.now() - timedelta(days=2)
        assert (
            await self._due(
                queue,
                bot_factory,
                make_source,
                clock,
                kind=SourceKind.FILE,
                settings={"recrawl_every_hours": 1},
                last_ingested_at=last,
            )
            == 0
        )

    async def test_crawl_sources_count_and_run_once(
        self,
        queue: IngestionQueue,
        bot_factory: BotFactory,
        make_source: SourceFactory,
        clock: FrozenClock,
    ) -> None:
        last = clock.now() - timedelta(days=2)
        bot = await bot_factory()
        for _ in range(3):
            await make_source(
                bot,
                kind=SourceKind.CRAWL,
                settings={"recrawl_every_hours": 1},
                last_ingested_at=last,
            )
        assert await queue.enqueue_recrawl_due() == 3
        # They are queued now, so a second sweep finds nothing new.
        assert await queue.enqueue_recrawl_due() == 0
        assert (await queue.stats())["pending"] == 3
