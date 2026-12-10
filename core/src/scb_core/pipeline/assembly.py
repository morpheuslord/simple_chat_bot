"""Builds the real answer pipeline and the services around it."""

from __future__ import annotations

from scb_core.clock import Clock
from scb_core.crypto import KeyDerivation, SecretBox
from scb_core.db import Database
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.images import KnowledgeImageStore
from scb_core.knowledge.retrieval import KnowledgeRetriever
from scb_core.llm.factory import ModelFactory
from scb_core.llm.price_updates import PriceCatalogStore
from scb_core.llm.prices import PriceBook, PriceTable
from scb_core.llm.providers import ProviderCredentialSealer, ProviderStore
from scb_core.llm.usage import StageUsageWriter, UsageRecorder
from scb_core.pipeline.cache import AnswerCache
from scb_core.pipeline.grounding import GroundingCheck
from scb_core.pipeline.guard import InputGuard
from scb_core.pipeline.judge import JudgeAgent
from scb_core.pipeline.pipeline import AnswerPipeline, PipelineSettings
from scb_core.pipeline.reply import ReplyAgent
from scb_core.pipeline.router import ReplyRouter
from scb_core.pipeline.spend import DailySpendLedger
from scb_core.redis_store import RedisStore
from scb_core.screening import SensitivityScanner
from scb_core.settings import AppSettings


class AnswerPipelineAssembly:
    """One place that wires the pipeline to the database, Redis and keys.

    The public app answers visitors with `pipeline()`. The admin app uses the
    same parts (retriever, model factory, credential sealer, spend ledger,
    price table) for the playground, test runs, retrieval preview and
    provider checks, so the dashboard sees exactly what visitors get.

    The local embedding model, the sensitivity scanner and the model factory
    can be passed in (tests do); otherwise the real ones are built. The
    embedding model loads lazily, on the first message.
    """

    def __init__(
        self,
        settings: AppSettings,
        database: Database,
        store: RedisStore,
        clock: Clock,
        *,
        embedder: KnowledgeEmbedder | None = None,
        scanner: SensitivityScanner | None = None,
        factory: ModelFactory | None = None,
        pipeline_settings: PipelineSettings | None = None,
        price_catalogs: PriceCatalogStore | None = None,
    ) -> None:
        self._settings = settings
        self._database = database
        self._pipeline_settings = pipeline_settings
        box = SecretBox.from_key_derivation(KeyDerivation.from_settings(settings))
        self.sealer = ProviderCredentialSealer(box)
        self.embedder = embedder or KnowledgeEmbedder()
        self.scanner = scanner or SensitivityScanner()
        self.factory = factory or ModelFactory(ProviderStore(database, self.sealer))
        self.retriever = KnowledgeRetriever(database, self.embedder)
        self.price_catalogs = price_catalogs or PriceCatalogStore(database)
        self.prices = PriceTable(database, clock, catalogs=self.price_catalogs)
        self.spend = DailySpendLedger(store, database, clock)
        self.cache = AnswerCache(store, clock, settings.retention_days)

    def pipeline(self) -> AnswerPipeline:
        recorder = UsageRecorder(PriceBook())
        return AnswerPipeline(
            guard=InputGuard(),
            retriever=self.retriever,
            factory=self.factory,
            reply_agent=ReplyAgent(recorder),
            judge=JudgeAgent(recorder),
            grounding=GroundingCheck(self.embedder, self.scanner),
            router=ReplyRouter(),
            recorder=recorder,
            spend=self.spend,
            settings=self._pipeline_settings,
            prices=self.prices,
            cache=self.cache,
        )

    def images(self) -> KnowledgeImageStore:
        return KnowledgeImageStore(self._database, self._settings.media_dir)

    def usage_writer(self) -> StageUsageWriter:
        return StageUsageWriter(self._database)
