"""Wires the worker together from environment settings."""

from __future__ import annotations

import logging
import sys
from datetime import timedelta
from pathlib import Path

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
    worker_job_timeout_s: float = 1800.0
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
        limits = ProcessingLimits(max_page_images=50 if tuning.worker_page_images else 0)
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
