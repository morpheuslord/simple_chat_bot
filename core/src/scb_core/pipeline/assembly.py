"""Builds the real answer pipeline from the shared services."""

from __future__ import annotations

import importlib
import logging
from typing import Any

from scb_core.clock import Clock
from scb_core.crypto import KeyDerivation, SecretBox
from scb_core.db import Database
from scb_core.knowledge.images import KnowledgeImageStore
from scb_core.knowledge.retrieval import KnowledgeRetriever
from scb_core.llm.factory import ModelFactory
from scb_core.llm.prices import PriceBook, PriceTable
from scb_core.llm.providers import ProviderCredentialSealer, ProviderStore
from scb_core.llm.usage import StageUsageWriter, UsageRecorder
from scb_core.pipeline.grounding import GroundingCheck
from scb_core.pipeline.guard import InputGuard
from scb_core.pipeline.judge import JudgeAgent
from scb_core.pipeline.pipeline import AnswerPipeline, PipelineSettings
from scb_core.pipeline.reply import ReplyAgent
from scb_core.pipeline.router import ReplyRouter
from scb_core.pipeline.spend import DailySpendLedger
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings

logger = logging.getLogger(__name__)


class AnswerPipelineAssembly:
    """One place that wires every pipeline part to the database, Redis and keys.

    The local embedding model and the sensitivity scanner come from the
    ingestion workstream (`KnowledgeEmbedder`, `SensitivityScanner`). They
    can be passed in; otherwise they are looked up by name, and when they
    are not installed `pipeline()` returns None so callers fall back to the
    "unavailable" responder instead of answering without checks.
    """

    EMBEDDER = ("scb_core.knowledge.embedding", "KnowledgeEmbedder")
    SCANNER = ("scb_core.screening", "SensitivityScanner")

    def __init__(
        self,
        settings: AppSettings,
        database: Database,
        store: RedisStore,
        clock: Clock,
        embedder: Any | None = None,
        scanner: Any | None = None,
        pipeline_settings: PipelineSettings | None = None,
    ) -> None:
        self._settings = settings
        self._database = database
        self._store = store
        self._clock = clock
        self._embedder = embedder
        self._scanner = scanner
        self._pipeline_settings = pipeline_settings

    def pipeline(self) -> AnswerPipeline | None:
        embedder = self._embedder or self._load(*self.EMBEDDER)
        scanner = self._scanner or self._load(*self.SCANNER)
        if embedder is None or scanner is None:
            logger.warning("embedding model or scanner missing; chat stays unavailable")
            return None
        box = SecretBox.from_key_derivation(KeyDerivation.from_settings(self._settings))
        recorder = UsageRecorder(PriceBook())
        return AnswerPipeline(
            guard=InputGuard(),
            retriever=KnowledgeRetriever(self._database, embedder),
            factory=ModelFactory(ProviderStore(self._database, ProviderCredentialSealer(box))),
            reply_agent=ReplyAgent(recorder),
            judge=JudgeAgent(recorder),
            grounding=GroundingCheck(embedder, scanner),
            router=ReplyRouter(),
            recorder=recorder,
            spend=DailySpendLedger(self._store, self._database, self._clock),
            settings=self._pipeline_settings,
            prices=PriceTable(self._database, self._clock),
        )

    def images(self) -> KnowledgeImageStore:
        return KnowledgeImageStore(self._database, self._settings.media_dir)

    def usage_writer(self) -> StageUsageWriter:
        return StageUsageWriter(self._database)

    @staticmethod
    def _load(module: str, name: str) -> Any | None:
        try:
            return getattr(importlib.import_module(module), name)()
        except (ImportError, AttributeError):
            return None
