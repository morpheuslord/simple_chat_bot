"""Wires the worker together from environment settings."""

from __future__ import annotations

import logging
import sys
from datetime import timedelta
from pathlib import Path
from typing import ClassVar, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.jobs import IngestionQueue
from scb_core.llm import PriceCatalogStore, PriceCatalogUpdater, PriceTable
from scb_core.pipeline.cache import CacheGenerations
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings

from scb_worker.ingestion.ingestor import SourceIngestor
from scb_worker.ingestion.media import MediaStore
from scb_worker.ingestion.repository import KnowledgeRepository
from scb_worker.maintenance import Heartbeat, RetentionCleaner, ScheduledTask
from scb_worker.processing import (
    ContextualRetrieval,
    ContextualRetrievalSettings,
    KnowledgeChunker,
    LlmRelations,
    LlmRelationSettings,
    OntologyExtractor,
    ProcessingLimits,
    SourceConverter,
    SourceProcessor,
)
from scb_worker.runner import RunnerSettings, WorkerRunner


class WorkerSettings(BaseSettings):
    """Worker-only tunables (environment variables, no prefix)."""

    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    worker_concurrency: int = 1
    worker_job_timeout_s: float = Field(default=3600.0, gt=0, allow_inf_nan=False)
    # Time Docling may spend converting one document (every pass together): the base for
    # any document, plus the per-page allowance for each PDF page. The total never goes
    # past CONVERSION_SHARE of the job timeout, so chunking, screening and embedding still
    # fit in the job after the slowest conversion; the base alone must fit there too.
    worker_document_timeout_s: float = Field(default=1200.0, gt=0, allow_inf_nan=False)
    worker_document_timeout_per_page_s: float = Field(default=6.0, ge=0, allow_inf_nan=False)
    worker_threads: int = 4
    worker_recrawl_check_s: float = 300.0
    worker_retention_check_s: float = 3600.0
    # How often to look whether the model price list is due, and how old it may get.
    worker_price_check_s: float = 3600.0
    worker_price_refresh_s: float = 86400.0
    # Model-written chunk context ("contextual retrieval"). Off: it costs a model call per
    # chunk, and no model is wired to the worker yet.
    worker_contextual_retrieval: bool = False
    # Keep a picture of each PDF page with text (held for review like every image).
    worker_page_images: bool = False
    # Model-extracted knowledge-graph relations. Off: it costs a model call per chunk, and
    # no model is wired to the worker yet. The deterministic graph is always built.
    worker_llm_relations: bool = False

    CONVERSION_SHARE: ClassVar[float] = 0.75

    @model_validator(mode="after")
    def _conversion_fits_in_job(self) -> Self:
        """Refuse to start with a conversion time limit the job timeout would cut short."""
        room = self.worker_job_timeout_s * self.CONVERSION_SHARE
        if self.worker_document_timeout_s > room:
            document, job = self.worker_document_timeout_s, self.worker_job_timeout_s
            raise ValueError(
                f"WORKER_DOCUMENT_TIMEOUT_S ({document:g} s) must be at most "
                f"{self.CONVERSION_SHARE:.0%} of WORKER_JOB_TIMEOUT_S ({job:g} s), "
                f"so at most {room:g} s: the rest of the job (chunking, screening, embedding) "
                "needs the remaining time. Lower WORKER_DOCUMENT_TIMEOUT_S or raise "
                "WORKER_JOB_TIMEOUT_S."
            )
        return self

    def processing_limits(self) -> ProcessingLimits:
        """The processing caps these settings ask for, the conversion ceiling included."""
        return ProcessingLimits(
            max_page_images=50 if self.worker_page_images else 0,
            document_timeout_s=self.worker_document_timeout_s,
            document_timeout_per_page_s=self.worker_document_timeout_per_page_s,
            max_document_timeout_s=self.worker_job_timeout_s * self.CONVERSION_SHARE,
        )


class WorkerApplication:
    """Builds the runner and its dependencies, and owns their cleanup."""

    def __init__(self, settings: AppSettings, tuning: WorkerSettings | None = None) -> None:
        self._settings = settings
        self._tuning = tuning or WorkerSettings()
        self._database = Database(settings.database_url)
        self._redis = RedisStore(settings.redis_url)
        self._clock = Clock()

    def build_runner(self) -> WorkerRunner:
        tuning, settings = self._tuning, self._settings
        limits = tuning.processing_limits()
        chunker = KnowledgeChunker(limits.max_chunk_tokens)
        if tuning.worker_contextual_retrieval:
            logging.getLogger(__name__).warning(
                "WORKER_CONTEXTUAL_RETRIEVAL is on but no model is wired to the worker yet; "
                "chunks keep their plain context line."
            )
        if tuning.worker_llm_relations:
            logging.getLogger(__name__).warning(
                "WORKER_LLM_RELATIONS is on but no model is wired to the worker yet; "
                "the knowledge graph keeps its deterministic relations."
            )
        ontology = OntologyExtractor()
        processor = SourceProcessor(
            converter=SourceConverter(limits, threads=tuning.worker_threads),
            chunker=chunker,
            contextual=ContextualRetrieval(
                chunker,
                contextualizer=None,
                settings=ContextualRetrievalSettings(enabled=tuning.worker_contextual_retrieval),
            ),
            limits=limits,
            ontology=ontology,
            relations=LlmRelations(
                ontology,
                extractor=None,
                settings=LlmRelationSettings(enabled=tuning.worker_llm_relations),
            ),
        )
        queue = IngestionQueue(self._redis, self._database, self._clock)
        ingestor = SourceIngestor(
            # Knowledge changes start a new answer-cache generation for the bot.
            KnowledgeRepository(self._database, listener=CacheGenerations(self._redis)),
            processor,
            KnowledgeEmbedder(),
            MediaStore(Path(settings.media_dir)),
        )
        cleaner = RetentionCleaner(self._database, self._clock, settings.retention_days)
        catalogs = PriceCatalogStore(self._database)
        prices = PriceCatalogUpdater(
            catalogs,
            PriceTable(self._database, self._clock, catalogs=catalogs),
            self._clock,
            interval=timedelta(seconds=tuning.worker_price_refresh_s),
        )
        tasks = [
            ScheduledTask(
                "recrawl", tuning.worker_recrawl_check_s, queue.enqueue_recrawl_due, self._redis
            ),
            ScheduledTask("retention", tuning.worker_retention_check_s, cleaner.run, self._redis),
            ScheduledTask(
                "price-catalog", tuning.worker_price_check_s, prices.refresh_if_due, self._redis
            ),
        ]
        runner_settings = RunnerSettings(
            concurrency=tuning.worker_concurrency, job_timeout_s=tuning.worker_job_timeout_s
        )
        return WorkerRunner(
            queue, ingestor, Heartbeat(self._redis, self._clock), tasks, runner_settings
        )

    async def run(self) -> None:
        logging.basicConfig(
            level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s"
        )
        runner = self.build_runner()
        runner.install_signal_handlers()
        try:
            await runner.run()
        finally:
            await self._redis.close()
            await self._database.dispose()
