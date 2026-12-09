import asyncio
import uuid

import pytest
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.knowledge.jobs import IngestionQueue
from scb_core.redis_store import RedisStore
from scb_core.testing import BotFactory

from .conftest import SourceFactory


@pytest.fixture
def queue(redis_store: RedisStore, database: Database, clock: FrozenClock) -> IngestionQueue:
    return IngestionQueue(redis_store, database, clock, visibility_s=60, max_attempts=3)


@pytest.fixture
async def source(bot_factory: BotFactory, make_source: SourceFactory) -> uuid.UUID:
    return await make_source(await bot_factory())


class TestClaimTokens:
    async def test_every_claim_gets_its_own_token(
        self, queue: IngestionQueue, source: uuid.UUID, clock: FrozenClock
    ) -> None:
        await queue.enqueue_source(source)
        first = await queue.claim_job()
        assert first is not None and first.source_id == source and first.token
        clock.advance(61)
        second = await queue.claim_job()
        assert second is not None and second.source_id == source
        assert second.token != first.token

    async def test_stale_worker_cannot_ack_or_extend_the_newer_claim(
        self, queue: IngestionQueue, source: uuid.UUID, clock: FrozenClock
    ) -> None:
        await queue.enqueue_source(source)
        stale = await queue.claim_job()
        clock.advance(61)  # worker A stalls, its claim expires
        fresh = await queue.claim_job()  # worker B takes over
        assert stale is not None and fresh is not None
        assert not await queue.ack(source, stale.token)
        assert not await queue.extend(source, stale.token)
        assert (await queue.stats())["processing"] == 1
        assert await queue.extend(source, fresh.token)
        assert await queue.ack(source, fresh.token)
        assert (await queue.stats())["processing"] == 0

    async def test_stale_retry_changes_nothing(
        self, queue: IngestionQueue, source: uuid.UUID, clock: FrozenClock
    ) -> None:
        await queue.enqueue_source(source)
        stale = await queue.claim_job()
        clock.advance(61)
        fresh = await queue.claim_job()
        assert stale is not None and fresh is not None
        for _ in range(5):  # many stale retries never exhaust attempts or requeue
            assert await queue.retry(source, stale.token) is False
        assert await queue.claim() is None
        assert (await queue.stats()) == {"pending": 0, "processing": 1, "dead": 0}
        assert await queue.ack(source, fresh.token)

    async def test_wrong_tokens_are_ignored(self, queue: IngestionQueue, source: uuid.UUID) -> None:
        await queue.enqueue_source(source)
        assert await queue.claim_job() is not None
        assert not await queue.ack(source, "not-a-token")
        assert not await queue.extend(source, "not-a-token")
        assert (await queue.stats())["processing"] == 1

    async def test_ack_of_an_unclaimed_source_is_a_no_op(
        self, queue: IngestionQueue, source: uuid.UUID
    ) -> None:
        assert not await queue.extend(source, "whatever")
        assert not await queue.ack(source, "whatever")
        assert (await queue.stats())["processing"] == 0

    async def test_token_less_calls_still_work(
        self, queue: IngestionQueue, source: uuid.UUID
    ) -> None:
        await queue.enqueue_source(source)
        assert await queue.claim() == source
        assert await queue.extend(source)
        assert await queue.ack(source)

    async def test_concurrent_claims_hand_out_distinct_tokens(
        self, queue: IngestionQueue, bot_factory: BotFactory, make_source: SourceFactory
    ) -> None:
        bot = await bot_factory()
        for _ in range(6):
            await queue.enqueue_source(await make_source(bot))
        jobs = [j for j in await asyncio.gather(*(queue.claim_job() for _ in range(10))) if j]
        assert len(jobs) == 6
        assert len({j.token for j in jobs}) == 6


class TestEnqueueWhileRunning:
    async def test_not_queued_alongside_its_own_run(
        self, queue: IngestionQueue, source: uuid.UUID
    ) -> None:
        await queue.enqueue_source(source)
        assert await queue.claim_job() is not None
        for _ in range(3):
            await queue.enqueue_source(source)
        assert (await queue.stats())["pending"] == 0
        assert await queue.claim() is None

    async def test_runs_exactly_once_more_after_the_current_run(
        self, queue: IngestionQueue, source: uuid.UUID
    ) -> None:
        await queue.enqueue_source(source)
        job = await queue.claim_job()
        assert job is not None
        await queue.enqueue_source(source)
        await queue.enqueue_source(source)
        assert await queue.ack(source, job.token)
        again = await queue.claim_job()
        assert again is not None and again.source_id == source
        assert await queue.ack(source, again.token)
        assert await queue.claim() is None

    async def test_stale_ack_does_not_release_the_deferred_run(
        self, queue: IngestionQueue, source: uuid.UUID, clock: FrozenClock
    ) -> None:
        await queue.enqueue_source(source)
        stale = await queue.claim_job()
        await queue.enqueue_source(source)
        clock.advance(61)
        fresh = await queue.claim_job()  # recovery requeues the lost job itself
        assert stale is not None and fresh is not None
        assert not await queue.ack(source, stale.token)
        assert await queue.ack(source, fresh.token)
        assert await queue.claim() is None

    async def test_unknown_source_is_still_an_error(self, queue: IngestionQueue) -> None:
        with pytest.raises(LookupError):
            await queue.enqueue_source(uuid.uuid4())
