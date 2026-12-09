"""Builds the admin app for real: database, Redis, sealed secrets, core services."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from scb_core.abuse import (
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
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.settings import AppSettings

from .app import AdminAppFactory, AdminServices
from .config import AdminConfig
from .services.bans import GatewayBanActions
from .services.bots import BotAdminService, MediaFiles
from .services.estimator import CostEstimator
from .services.identity import (
    AdminIpHasher,
    RedisEphemeralStore,
    SqlAdminDirectory,
    SqlAuditSink,
    SqlSessionStore,
)
from .services.knowledge import SqlKnowledgeService
from .services.lab import BanAdminFacade, NotYetWired, SqlTestLabService
from .services.providers import (
    NoDefaultPrices,
    SqlPriceService,
    SqlProviderService,
    SqlSettingsService,
)
from .services.reports import SqlBanReader, SqlCostService, SqlOverviewService, SqlRequestLogService


@dataclass
class Integrations:
    """Pieces owned by other workstreams. Anything left out answers 503 until it is wired."""

    ingestion_queue: Any = field(default_factory=lambda: NotYetWired("The ingestion queue"))
    retrieval: Any = field(default_factory=lambda: NotYetWired("Retrieval"))
    test_runner: Any = field(default_factory=lambda: NotYetWired("Test runs"))
    playground: Any = field(default_factory=lambda: NotYetWired("The playground"))
    provider_probe: Any = field(default_factory=lambda: NotYetWired("Provider checks"))
    default_prices: Any = field(default_factory=NoDefaultPrices)


class AdminRuntime:
    """Wires the real services from AppSettings, a Database and a RedisStore."""

    CSRF_LABEL = "scb/admin/csrf/v1"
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

    def config(self) -> AdminConfig:
        s = self._settings
        return AdminConfig(
            environment=s.environment.value,
            csrf_key=self._keys.derive(self.CSRF_LABEL),
            media_dir=str(s.media_dir),
            bootstrap_email=s.admin_bootstrap_email,
            bootstrap_password=s.admin_bootstrap_password,
            cf_access_team_domain=s.cf_access_team_domain,
            cf_access_aud=s.cf_access_aud,
            trusted_proxies=s.admin_trusted_proxies,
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
        actions = GatewayBanActions(
            db, bans, ExemptionList(db, self._redis), scores, resolver, self._clock
        )
        return AdminServices(
            clock=self._clock,
            sealer=self._box,
            ephemeral=RedisEphemeralStore(self._redis),
            directory=SqlAdminDirectory(db),
            sessions=SqlSessionStore(db),
            audit_sink=SqlAuditSink(db, AdminIpHasher(resolver)),
            bots=BotAdminService(BotRepository(db), db, files, s.chat_domain),
            knowledge=SqlKnowledgeService(db, files, i.ingestion_queue, i.retrieval),
            request_log=SqlRequestLogService(db, self._clock, scores),
            bans=BanAdminFacade(reader, actions),
            providers=SqlProviderService(db, self._box, i.provider_probe),
            prices=SqlPriceService(db, i.default_prices),
            settings=SqlSettingsService(db, s, ring, self._clock),
            overview=SqlOverviewService(db, self._clock),
            playground=i.playground,
            test_lab=SqlTestLabService(db, i.test_runner),
            cost=SqlCostService(db, self._clock, CostEstimator(db)),
        )

    def build(self) -> FastAPI:
        return AdminAppFactory(self.config(), self.services()).build()


def create_admin_app(settings: AppSettings | None = None) -> FastAPI:
    """Entry point for `scb-api serve admin`: opens the database and Redis and builds the app."""
    from scb_core.settings import get_settings

    settings = settings or get_settings()
    database = Database(settings.database_url)
    redis = RedisStore(settings.redis_url)
    runtime = AdminRuntime(settings, database, redis)
    factory = AdminAppFactory(
        runtime.config(), runtime.services(), closers=[database.dispose, redis.close]
    )
    return factory.build()
