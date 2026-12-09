"""The consumer loop: claims jobs, runs them with a timeout, and shuts down cleanly."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import uuid

from pydantic import BaseModel, Field
from scb_core.knowledge.jobs import IngestionQueue

from scb_worker.ingestion.ingestor import SourceIngestor
from scb_worker.maintenance import Heartbeat, ScheduledTask

log = logging.getLogger(__name__)


class RunnerSettings(BaseModel):
    """Tunables for the loop. Defaults suit one small worker."""

    concurrency: int = Field(default=1, ge=1, le=8)
    job_timeout_s: float = Field(default=1800.0, gt=0)
    poll_interval_s: float = Field(default=2.0, gt=0)
    shutdown_grace_s: float = Field(default=25.0, ge=0)
    extend_interval_s: float = Field(default=60.0, gt=0)


class WorkerRunner:
    """Runs consumers, scheduled tasks and the heartbeat until asked to stop."""

    def __init__(
        self,
        queue: IngestionQueue,
        ingestor: SourceIngestor,
        heartbeat: Heartbeat,
        tasks: list[ScheduledTask] | None = None,
        settings: RunnerSettings | None = None,
    ) -> None:
        self._queue = queue
        self._ingestor = ingestor
        self._heartbeat = heartbeat
        self._tasks = tasks or []
        self._settings = settings or RunnerSettings()
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    def install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.request_stop)

    async def run(self) -> None:
        """Run until `request_stop`. Jobs in flight get `shutdown_grace_s` to finish."""
        background = [asyncio.create_task(self._beat_loop())]
        background += [asyncio.create_task(task.loop(self._stop)) for task in self._tasks]
        consumers = [
            asyncio.create_task(self._consume()) for _ in range(self._settings.concurrency)
        ]
        await self._stop.wait()
        _, pending = await asyncio.wait(consumers, timeout=self._settings.shutdown_grace_s)
        for task in (*pending, *background):
            task.cancel()
        await asyncio.gather(*pending, *background, return_exceptions=True)

    async def _beat_loop(self) -> None:
        while True:
            with contextlib.suppress(Exception):
                await self._heartbeat.beat()
            await asyncio.sleep(Heartbeat.INTERVAL_S)

    async def _consume(self) -> None:
        while not self._stop.is_set():
            try:
                job = await self._queue.claim_job()
            except Exception:
                log.exception("could not claim a job")
                job = None
            if job is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), self._settings.poll_interval_s)
                continue
            await self.process(job.source_id, job.token)

    async def process(self, source_id: uuid.UUID, token: str = "") -> None:
        """Run one claimed job and settle it: ack, retry, or leave it for recovery."""
        keeper = asyncio.create_task(self._keep_alive(source_id, token))
        try:
            await asyncio.wait_for(self._ingestor.ingest(source_id), self._settings.job_timeout_s)
            await self._queue.ack(source_id, token)
        except TimeoutError:
            await self._ingestor.fail(source_id, SourceIngestor.TIMEOUT_ERROR)
            await self._queue.ack(source_id, token)
        except asyncio.CancelledError:
            # Shutting down mid-job: the claim expires and another worker picks it up.
            await self._ingestor.requeue_status(source_id)
            raise
        except Exception:
            log.exception("ingestion of %s crashed", source_id)
            if await self._queue.retry(source_id, token):
                await self._ingestor.requeue_status(source_id)
        finally:
            keeper.cancel()
            await asyncio.gather(keeper, return_exceptions=True)

    async def _keep_alive(self, source_id: uuid.UUID, token: str) -> None:
        while True:
            await asyncio.sleep(self._settings.extend_interval_s)
            with contextlib.suppress(Exception):
                await self._queue.extend(source_id, token)
