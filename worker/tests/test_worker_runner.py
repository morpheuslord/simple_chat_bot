# ruff: noqa: ASYNC109, ASYNC110
"""The consumer loop against real Redis and Postgres, with a scriptable fake ingestor."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import SourceStatus
from scb_core.knowledge.jobs import IngestionQueue
from scb_core.redis_store import RedisStore
from scb_core.testing import BotFactory
from scb_worker.ingestion.ingestor import IngestOutcome, SourceIngestor
from scb_worker.maintenance import Heartbeat, ScheduledTask
from scb_worker.runner import RunnerSettings, WorkerRunner

from conftest import SourceFactory  # isort: skip

Behaviour = Callable[[uuid.UUID], Awaitable[IngestOutcome]]


class ScriptedIngestor(SourceIngestor):
    """Stands in for the real ingestor; behaviour is set per test."""

    def __init__(self, database: Database) -> None:
        self.calls: list[uuid.UUID] = []
        self.failed: list[tuple[uuid.UUID, str | None]] = []
        self.requeued: list[uuid.UUID] = []
        self.behaviour: Behaviour = self._ok
        self.running = asyncio.Event()

    async def _ok(self, source_id: uuid.UUID) -> IngestOutcome:
        return IngestOutcome.READY

    async def ingest(self, source_id: uuid.UUID) -> IngestOutcome:
        self.calls.append(source_id)
        self.running.set()
        return await self.behaviour(source_id)

    async def fail(self, source_id: uuid.UUID, message: str | None = None) -> None:
        self.failed.append((source_id, message))

    async def requeue_status(self, source_id: uuid.UUID) -> None:
        self.requeued.append(source_id)


@pytest.fixture
def clock_queue(redis_store: RedisStore, database: Database, clock: FrozenClock) -> IngestionQueue:
    return IngestionQueue(redis_store, database, clock, visibility_s=60, max_attempts=3)


@pytest.fixture
def ingestor(database: Database) -> ScriptedIngestor:
    return ScriptedIngestor(database)


@pytest.fixture
def sources(database: Database, tmp_path: Any) -> SourceFactory:
    return SourceFactory(database, tmp_path)


def make_runner(
    queue: IngestionQueue,
    ingestor: ScriptedIngestor,
    redis_store: RedisStore,
    clock: FrozenClock,
    tasks: list[ScheduledTask] | None = None,
    **tuning: Any,
) -> WorkerRunner:
    settings = RunnerSettings(poll_interval_s=0.02, shutdown_grace_s=2, **tuning)
    return WorkerRunner(queue, ingestor, Heartbeat(redis_store, clock), tasks, settings)


async def run_until(
    runner: WorkerRunner, condition: Callable[[], Awaitable[bool] | bool], timeout: float = 10
) -> None:
    """Run the loop in the background until `condition` holds, then stop it cleanly."""
    task = asyncio.create_task(runner.run())
    try:
        async with asyncio.timeout(timeout):
            while True:
                result = condition()
                if (await result) if asyncio.iscoroutine(result) else result:
                    break
                await asyncio.sleep(0.02)
    finally:
        runner.request_stop()
        await asyncio.wait_for(task, 10)


async def enqueue(
    queue: IngestionQueue, sources: SourceFactory, bot: Any, n: int = 1
) -> list[uuid.UUID]:
    ids = [await sources.url(bot, "https://example.com/") for _ in range(n)]
    for source in ids:
        await queue.enqueue_source(source)
    return ids


class TestConsumer:
    async def test_processes_queued_jobs_and_acks(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        ids = await enqueue(clock_queue, sources, await bot_factory(), 3)
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        await run_until(runner, lambda: len(ingestor.calls) == 3)
        assert ingestor.calls == ids
        assert await clock_queue.stats() == {"pending": 0, "processing": 0, "dead": 0}

    async def test_idle_loop_waits_and_stops_quickly(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
    ) -> None:
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        await run_until(runner, lambda: True)
        assert ingestor.calls == []

    async def test_concurrency_runs_jobs_in_parallel(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        await enqueue(clock_queue, sources, await bot_factory(), 3)
        gate = asyncio.Event()
        active = 0
        peak = 0

        async def slow(_: uuid.UUID) -> IngestOutcome:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await gate.wait()
            active -= 1
            return IngestOutcome.READY

        ingestor.behaviour = slow
        runner = make_runner(clock_queue, ingestor, redis_store, clock, concurrency=3)
        task = asyncio.create_task(runner.run())
        async with asyncio.timeout(5):
            while peak < 3:
                await asyncio.sleep(0.02)
        gate.set()
        runner.request_stop()
        await task
        assert peak == 3

    async def test_default_concurrency_is_one(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        await enqueue(clock_queue, sources, await bot_factory(), 2)
        gate = asyncio.Event()
        peak = active = 0

        async def slow(_: uuid.UUID) -> IngestOutcome:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            return IngestOutcome.READY

        ingestor.behaviour = slow
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        await run_until(runner, lambda: len(ingestor.calls) == 2 and active == 0)
        assert peak == 1
        gate.set()


class TestFailureHandling:
    async def test_crash_is_retried_then_succeeds(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        [source] = await enqueue(clock_queue, sources, await bot_factory())
        attempts = 0

        async def flaky(_: uuid.UUID) -> IngestOutcome:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise RuntimeError("transient")
            return IngestOutcome.READY

        ingestor.behaviour = flaky
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        await run_until(runner, lambda: attempts == 3)
        assert ingestor.requeued == [source, source]
        assert (await clock_queue.stats())["processing"] == 0

    async def test_crash_beyond_attempts_marks_source_failed(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        [source] = await enqueue(clock_queue, sources, await bot_factory())

        async def broken(_: uuid.UUID) -> IngestOutcome:
            raise RuntimeError("always")

        ingestor.behaviour = broken
        runner = make_runner(clock_queue, ingestor, redis_store, clock)

        async def failed() -> bool:
            return (await sources.row(source)).status is SourceStatus.FAILED

        await run_until(runner, failed)
        assert len(ingestor.calls) == 3
        assert (await clock_queue.stats())["dead"] == 1
        assert (await sources.row(source)).error == IngestionQueue.DEAD_ERROR

    async def test_timeout_fails_the_source_and_moves_on(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        stuck, fine = await enqueue(clock_queue, sources, await bot_factory(), 2)

        async def behave(source_id: uuid.UUID) -> IngestOutcome:
            if source_id == stuck:
                await asyncio.sleep(30)
            return IngestOutcome.READY

        ingestor.behaviour = behave
        runner = make_runner(clock_queue, ingestor, redis_store, clock, job_timeout_s=0.2)
        await run_until(runner, lambda: fine in ingestor.calls)
        assert ingestor.failed == [(stuck, SourceIngestor.TIMEOUT_ERROR)]
        assert (await clock_queue.stats())["processing"] == 0

    async def test_claim_errors_do_not_kill_the_loop(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        [source] = await enqueue(clock_queue, sources, await bot_factory())
        real_claim = clock_queue.claim
        broken_once = False

        async def flaky_claim() -> uuid.UUID | None:
            nonlocal broken_once
            if not broken_once:
                broken_once = True
                raise ConnectionError("redis hiccup")
            return await real_claim()

        monkeypatch.setattr(clock_queue, "claim", flaky_claim)
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        await run_until(runner, lambda: source in ingestor.calls)


class TestShutdown:
    async def test_stop_lets_the_current_job_finish(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        first, second = await enqueue(clock_queue, sources, await bot_factory(), 2)
        release = asyncio.Event()
        done: list[uuid.UUID] = []

        async def behave(source_id: uuid.UUID) -> IngestOutcome:
            await release.wait()
            done.append(source_id)
            return IngestOutcome.READY

        ingestor.behaviour = behave
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        task = asyncio.create_task(runner.run())
        await asyncio.wait_for(ingestor.running.wait(), 5)
        runner.request_stop()  # SIGTERM arrives mid-job
        await asyncio.sleep(0.1)
        assert not task.done()
        release.set()
        await asyncio.wait_for(task, 5)
        assert done == [first]  # finished the running job, did not start the next
        assert (await clock_queue.stats()) == {"pending": 1, "processing": 0, "dead": 0}
        assert second not in ingestor.calls

    async def test_job_still_running_after_grace_is_requeued(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        [source] = await enqueue(clock_queue, sources, await bot_factory())

        async def forever(_: uuid.UUID) -> IngestOutcome:
            await asyncio.sleep(60)
            return IngestOutcome.READY

        ingestor.behaviour = forever
        settings = RunnerSettings(poll_interval_s=0.02, shutdown_grace_s=0.1)
        runner = WorkerRunner(clock_queue, ingestor, Heartbeat(redis_store, clock), [], settings)
        task = asyncio.create_task(runner.run())
        await asyncio.wait_for(ingestor.running.wait(), 5)
        runner.request_stop()
        await asyncio.wait_for(task, 5)
        assert ingestor.requeued == [source]
        assert ingestor.failed == []
        # the claim was not acknowledged, so after the visibility timeout it comes back
        clock.advance(61)
        assert await clock_queue.claim() == source

    async def test_signal_handlers_install(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
    ) -> None:
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        runner.install_signal_handlers()
        task = asyncio.create_task(runner.run())
        await asyncio.sleep(0.1)
        import os
        import signal

        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(task, 5)


class TestCrashRecovery:
    async def test_job_claimed_by_a_dead_worker_is_finished_by_the_next(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        [source] = await enqueue(clock_queue, sources, await bot_factory())
        assert await clock_queue.claim() == source  # worker A claims, then is killed
        runner = make_runner(clock_queue, ingestor, redis_store, clock)  # worker B starts
        task = asyncio.create_task(runner.run())
        await asyncio.sleep(0.2)
        assert ingestor.calls == []  # A's claim has not expired yet
        clock.advance(61)
        async with asyncio.timeout(5):
            while not ingestor.calls:
                await asyncio.sleep(0.02)
        runner.request_stop()
        await task
        assert ingestor.calls == [source]
        assert await clock_queue.stats() == {"pending": 0, "processing": 0, "dead": 0}

    async def test_keep_alive_extends_the_claim_of_a_long_job(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        [source] = await enqueue(clock_queue, sources, await bot_factory())
        release = asyncio.Event()

        async def long(_: uuid.UUID) -> IngestOutcome:
            await release.wait()
            return IngestOutcome.READY

        ingestor.behaviour = long
        runner = make_runner(clock_queue, ingestor, redis_store, clock, extend_interval_s=0.05)
        task = asyncio.create_task(runner.run())
        await asyncio.wait_for(ingestor.running.wait(), 5)
        for _ in range(4):
            clock.advance(40)
            await asyncio.sleep(0.15)  # lets the keeper extend
        # another worker polling now must not see the job as expired
        assert await clock_queue.claim() is None
        release.set()
        runner.request_stop()
        await task
        assert source in ingestor.calls


class TestScheduleAndHeartbeat:
    async def test_heartbeat_is_written_and_expires(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        beat = Heartbeat(redis_store, clock)
        assert not await beat.is_alive()
        await beat.beat()
        assert await beat.is_alive()
        await redis_store.client.delete(redis_store.key("worker", "heartbeat"))
        assert not await beat.is_alive()

    async def test_running_worker_beats(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
    ) -> None:
        runner = make_runner(clock_queue, ingestor, redis_store, clock)
        beat = Heartbeat(redis_store, clock)
        await run_until(runner, beat.is_alive)

    async def test_scheduled_task_runs_and_is_locked_between_workers(
        self, redis_store: RedisStore
    ) -> None:
        runs = 0

        async def action() -> None:
            nonlocal runs
            runs += 1

        one = ScheduledTask("demo", 60, action, redis_store)
        two = ScheduledTask("demo", 60, action, redis_store)
        assert await one.run_once() is True
        assert await two.run_once() is False  # another worker already did this round
        assert runs == 1

    async def test_failing_task_is_contained(self, redis_store: RedisStore) -> None:
        async def boom() -> None:
            raise RuntimeError("nope")

        assert await ScheduledTask("boom", 60, boom, redis_store).run_once() is True

    async def test_tasks_run_inside_the_worker_loop(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
    ) -> None:
        runs = 0

        async def action() -> None:
            nonlocal runs
            runs += 1

        task = ScheduledTask("tick", 0.05, action, redis_store)
        runner = make_runner(clock_queue, ingestor, redis_store, clock, tasks=[task])
        await run_until(runner, lambda: runs >= 1)

    async def test_recrawl_task_enqueues_due_sources(
        self,
        clock_queue: IngestionQueue,
        ingestor: ScriptedIngestor,
        redis_store: RedisStore,
        clock: FrozenClock,
        sources: SourceFactory,
        bot_factory: BotFactory,
    ) -> None:
        from datetime import timedelta

        bot = await bot_factory()
        source = await sources.url(bot, "https://example.com/", settings={"recrawl_every_hours": 1})
        async with sources._database.session() as session:
            from scb_core.db.models import KnowledgeSource

            row = await session.get(KnowledgeSource, source)
            assert row is not None
            row.status = SourceStatus.READY
            row.last_ingested_at = clock.now() - timedelta(hours=2)
            await session.commit()
        task = ScheduledTask("recrawl", 60, clock_queue.enqueue_recrawl_due, redis_store)
        runner = make_runner(clock_queue, ingestor, redis_store, clock, tasks=[task])
        await run_until(runner, lambda: source in ingestor.calls)
