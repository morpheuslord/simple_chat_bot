"""Builds the admin app for real: database, Redis, sealed secrets, core services."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from scb_core.abuse import (
    AbuseGuard,
    BanService,
    ExemptionList,
    GatewayPolicyStore,
    IdentityResolver,
    ScoreKeeper,
)
from scb_core.bots import BotRepository
from scb_core.clock import Clock
from scb_core.crypto import KeyDerivation, SecretBox, SigningKeyRing
from scb_core.db import Database
from scb_core.knowledge.jobs import IngestionQueue as CoreIngestionQueue
from scb_core.knowledge.topics import TopicSummaryStore
from scb_core.llm import PriceCatalogFetcher, PriceCatalogUpdater
from scb_core.pipeline.assembly import AnswerPipelineAssembly
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.settings import AppSettings

from .app import AdminAppFactory, AdminServices
from .config import AdminConfig
from .ports import AbuseInspector, IngestionQueue
from .services.bans import GatewayBanActions
from .services.bots import BotAdminService, MediaFiles
from .services.identity import (
    AdminIpHasher,
    RedisEphemeralStore,
    SqlAdminDirectory,
    SqlAuditSink,
    SqlRecoveryCodeStore,
    SqlSessionStore,
)
from .services.knowledge import SqlKnowledgeService
from .services.lab import BanAdminFacade, SqlTestLabService
from .services.playground import PipelinePlayground, PipelineRunExecutor, TestModeRunner
from .services.providers import (
    ModelProbe,
    SqlPriceService,
    SqlProviderService,
    SqlSettingsService,
)
from .services.remote_access import RedisConnectorStatus, SqlRemoteAccessStore
from .services.reports import SqlBanReader, SqlCostService, SqlOverviewService, SqlRequestLogService


@dataclass
class Integrations:
    """Parts the admin app shares with the rest of the platform.

    Left as None, the real ones are built: the answer pipeline assembly (the
    same retriever, model factory, credential sealer and spend ledger the
    public app uses, with the stored genai-prices catalog), the worker's
    ingestion queue, and the downloader "Refresh now" uses. Tests pass their own.
    """

    assembly: AnswerPipelineAssembly | None = None
    ingestion_queue: IngestionQueue | None = None
    price_fetcher: PriceCatalogFetcher | None = None


class AdminRuntime:
    """Wires the real services from AppSettings, a Database and a RedisStore."""

    CSRF_LABEL = "scb/admin/csrf/v1"
    RECOVERY_LABEL = "scb/admin/recovery-codes/v1"
    IP_HASH_LABEL = "scb/ip-hash/v1"  # the gateway hashes addresses with this label too

    def __init__(
        self,
        settings: AppSettings,
        database: Database,
        redis: RedisStore,
        clock: Clock | None = None,
        integrations: Integrations | None = None,
    ) -> None:
        self._settings = settings
        self._db = database
        self._redis = redis
        self._clock = clock or Clock()
        self._integrations = integrations or Integrations()
        self._keys = KeyDerivation.from_settings(settings)
        self._box = SecretBox.from_key_derivation(self._keys)
        self.assembly = self._integrations.assembly or AnswerPipelineAssembly(
            settings, database, redis, self._clock
        )
        self.queue: IngestionQueue = self._integrations.ingestion_queue or CoreIngestionQueue(
            redis, database, self._clock
        )
        self.executor: PipelineRunExecutor | None = None

    def config(self) -> AdminConfig:
        s = self._settings
        return AdminConfig(
            environment=s.environment.value,
            csrf_key=self._keys.derive(self.CSRF_LABEL),
            recovery_code_key=self._keys.derive(self.RECOVERY_LABEL),
            media_dir=str(s.media_dir),
            bootstrap_email=s.admin_bootstrap_email,
            bootstrap_password=s.admin_bootstrap_password,
            cf_access_team_domain=s.cf_access_team_domain,
            cf_access_aud=s.cf_access_aud,
            trusted_proxies=s.admin_trusted_proxies,
            chat_domain=s.chat_domain,
        )

    def services(self) -> AdminServices:
        s, db, i = self._settings, self._db, self._integrations
        files = MediaFiles(Path(s.media_dir))
        ring = SigningKeyRing(db, self._box, self._clock)
        reader = SqlBanReader(db, self._clock)
        resolver = IdentityResolver(self._keys.derive(self.IP_HASH_LABEL))
        scores = ScoreKeeper(self._redis, self._clock)
        policies = GatewayPolicyStore(db, self._clock)
        bans = BanService(db, self._redis, self._clock, policies, RequestLog(db, self._clock))
        exemptions = ExemptionList(db, self._redis)
        guard = self._guard(scores, bans, exemptions, policies)
        actions = GatewayBanActions(db, bans, exemptions, scores, resolver, self._clock, guard)
        a = self.assembly
        repository = BotRepository(db)
        catalogs = a.price_catalogs
        topics = TopicSummaryStore(db, listener=a.cache.generations)
        knowledge = SqlKnowledgeService(db, files, self.queue, a.retriever, topics)
        runner = TestModeRunner(repository, a.pipeline(), a.spend, a.usage_writer(), knowledge)
        self.executor = PipelineRunExecutor(db, runner)
        return AdminServices(
            clock=self._clock,
            sealer=self._box,
            ephemeral=RedisEphemeralStore(self._redis),
            directory=SqlAdminDirectory(db),
            sessions=SqlSessionStore(db),
            recovery_codes=SqlRecoveryCodeStore(db),
            remote_access=SqlRemoteAccessStore(db),
            connector_status=RedisConnectorStatus(self._redis),
            audit_sink=SqlAuditSink(db, AdminIpHasher(resolver)),
            bots=BotAdminService(repository, db, files, s.chat_domain, a.factory, a.cache),
            knowledge=knowledge,
            request_log=SqlRequestLogService(db, self._clock, guard),
            bans=BanAdminFacade(reader, actions),
            providers=SqlProviderService(db, a.sealer, ModelProbe(db, repository, a.factory)),
            prices=SqlPriceService(
                db,
                a.prices,
                catalogs,
                PriceCatalogUpdater(catalogs, a.prices, self._clock, i.price_fetcher),
                repository,
                self._clock,
            ),
            settings=SqlSettingsService(db, s, ring, self._clock),
            overview=SqlOverviewService(db, self._clock),
            playground=PipelinePlayground(runner),
            test_lab=SqlTestLabService(db, self.executor),
            cost=SqlCostService(db, self._clock, a.prices),
        )

    def _guard(
        self,
        scores: ScoreKeeper,
        bans: BanService,
        exemptions: ExemptionList,
        policies: GatewayPolicyStore,
    ) -> AbuseInspector:
        """The gateway's AbuseGuard, for score explanations and forgiving mistaken bans.

        The ignores below cover the window before the graded-ban guard (SignalLog,
        explain, forgive) is merged into core; they are no-ops afterwards.
        """
        from scb_core.abuse.signals import (  # type: ignore[import-not-found,unused-ignore]
            SignalLog,
        )

        guard = AbuseGuard(  # type: ignore[call-arg,unused-ignore]
            scores=scores,
            signals=SignalLog(self._redis, self._clock),
            bans=bans,
            exemptions=exemptions,
            policies=policies,
            store=self._redis,
            clock=self._clock,
        )
        return guard  # type: ignore[return-value,unused-ignore]

    def build(self) -> FastAPI:
        return AdminAppFactory(self.config(), self.services()).build()


def create_admin_app(settings: AppSettings | None = None) -> FastAPI:
    """Entry point for `scb-api serve admin`: opens the database and Redis and builds the app."""
    from scb_core.settings import get_settings

    settings = settings or get_settings()
    database = Database(settings.database_url)
    redis = RedisStore(settings.redis_url)
    runtime = AdminRuntime(settings, database, redis)
    services = runtime.services()
    closers = [database.dispose, redis.close]
    if runtime.executor is not None:
        closers.insert(0, runtime.executor.close)
    factory = AdminAppFactory(runtime.config(), services, closers=closers)
    return factory.build()
