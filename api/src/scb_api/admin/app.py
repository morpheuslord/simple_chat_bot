"""Builds the admin FastAPI app from injected services."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from .auth_service import AdminAccountService, AdminBootstrapper, AuthService
from .config import AdminConfig
from .errors import ErrorHandlers
from .ports import (
    AdminDirectory,
    AuditSink,
    BanAdminService,
    BotService,
    Clock,
    ConnectorStatusSource,
    CostService,
    DomainProbe,
    EphemeralStore,
    IpIntelStore,
    IpReputationSource,
    KnowledgeService,
    LabService,
    OverviewService,
    PlaygroundService,
    PriceService,
    ProviderService,
    RecoveryCodeStore,
    RemoteAccessStore,
    RequestLogService,
    Sealer,
    SessionStore,
    SettingsService,
)
from .routes.auth import AuthRoutes
from .routes.bots import BotRoutes
from .routes.gateway import BanRoutes, RequestLogRoutes
from .routes.ip_intel import IpIntelRoutes
from .routes.knowledge import KnowledgeRoutes
from .routes.lab import CostRoutes, PlaygroundRoutes
from .routes.providers import ProviderRoutes
from .routes.system import AdminRoutes, RemoteAccessRoutes, SettingsRoutes
from .security.audit import AuditRecorder
from .security.cloudflare import JwksSource
from .security.cookies import CookiePolicy
from .security.guard import AuthGuard, ClientIp
from .security.limits import BodyLimitMiddleware
from .security.passwords import PasswordHasher
from .security.recovery import RecoveryCodes
from .security.remote import AccessVerifiers, RemoteAccessMiddleware, RemoteAccessSettings
from .security.sessions import SessionManager
from .security.throttle import LoginThrottle
from .security.totp import TotpPolicy, TotpService
from .security.uploads import UploadValidator
from .services.ip_intel import (
    AbuseIpdbClient,
    IpIntelService,
    IpReputationCache,
    MemoryIpIntelStore,
)
from .services.remote_access import (
    HttpDomainProbe,
    MemoryRemoteAccessStore,
    NoConnectorStatus,
    RemoteAccessService,
)

API_PREFIX = "/api/v1"


@dataclass
class AdminServices:
    """Everything the admin app depends on, built by the process entrypoint."""

    clock: Clock
    sealer: Sealer
    ephemeral: EphemeralStore
    directory: AdminDirectory
    sessions: SessionStore
    audit_sink: AuditSink
    bots: BotService
    knowledge: KnowledgeService
    request_log: RequestLogService
    bans: BanAdminService
    providers: ProviderService
    prices: PriceService
    settings: SettingsService
    overview: OverviewService
    playground: PlaygroundService
    test_lab: LabService
    cost: CostService
    password_hasher: PasswordHasher | None = None
    jwks: JwksSource | None = None
    # Left as None: no recovery codes are issued or accepted.
    recovery_codes: RecoveryCodeStore | None = None
    # Left as None (tests): settings kept in memory, no connector, a real HTTPS probe.
    remote_access: RemoteAccessStore | None = None
    connector_status: ConnectorStatusSource | None = None
    domain_probe: DomainProbe | None = None
    # Left as None (tests): AbuseIPDB settings kept in memory, the real AbuseIPDB client.
    ip_intel: IpIntelStore | None = None
    ip_reputation: IpReputationSource | None = None


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Gives each request an id and adds the standard response headers."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.request_id = secrets.token_hex(8)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


class AdminAppFactory:
    """Wires services, guards and route groups into one FastAPI app."""

    def __init__(
        self,
        config: AdminConfig,
        services: AdminServices,
        closers: Sequence[Callable[[], Awaitable[None]]] = (),
    ) -> None:
        self._closers = closers
        self._config = config
        self._s = services
        hasher = services.password_hasher or PasswordHasher()
        self._hasher = hasher
        self._client_ip = ClientIp(config)
        self._cookies = CookiePolicy(config, self._client_ip)
        self._sessions = SessionManager(
            config,
            services.clock,
            services.directory,
            services.sessions,
            services.ephemeral,
            services.sealer,
        )
        self._guard = AuthGuard(self._cookies, self._sessions)
        self._audit = AuditRecorder(services.audit_sink, self._client_ip)
        self._uploads = UploadValidator(Path(config.media_dir) / UploadValidator.STAGING_DIR)
        self._totp = TotpService(services.clock, services.sealer, services.ephemeral)
        totp_policy = TotpPolicy(services.settings)
        recovery = None
        if services.recovery_codes is not None:
            key = config.recovery_code_key or RecoveryCodes.key_from(config.csrf_key)
            recovery = RecoveryCodes(key, services.recovery_codes)
        self._auth = AuthService(
            services.directory,
            hasher,
            self._totp,
            self._sessions,
            LoginThrottle(config, services.ephemeral),
            totp_policy,
            recovery,
        )
        self._accounts = AdminAccountService(
            services.directory, hasher, self._sessions, totp_policy, recovery
        )
        self._bootstrap = AdminBootstrapper(config, services.directory, hasher)
        remote_store = services.remote_access or MemoryRemoteAccessStore()
        self._remote_settings = RemoteAccessSettings(config, remote_store, services.clock)
        self._remote = RemoteAccessService(
            config,
            self._remote_settings,
            remote_store,
            services.sealer,
            services.connector_status or NoConnectorStatus(),
            services.domain_probe or HttpDomainProbe(),
            services.ephemeral,
            services.clock,
        )
        self._ip_intel = IpIntelService(
            config,
            services.ip_intel or MemoryIpIntelStore(),
            services.sealer,
            services.ip_reputation or AbuseIpdbClient(services.clock),
            IpReputationCache(services.ephemeral),
        )

    def build(self) -> FastAPI:
        app = FastAPI(
            title="Admin API",
            lifespan=self._lifespan,
            docs_url="/docs" if self._config.docs_enabled else None,
            redoc_url="/redoc" if self._config.docs_enabled else None,
            openapi_url="/openapi.json" if self._config.docs_enabled else None,
        )
        ErrorHandlers().install(app)
        self._add_middleware(app)

        auth_routes = AuthRoutes(
            self._audit,
            self._config,
            self._auth,
            self._guard,
            self._cookies,
            self._sessions,
            self._client_ip,
        )
        # Every route in `protected` needs a signed-in admin and a CSRF token.
        protected = APIRouter(
            prefix=API_PREFIX,
            dependencies=[Depends(self._guard.require_admin), Depends(self._guard.csrf_protect)],
        )
        s, a = self._s, self._audit
        groups = [
            auth_routes,
            BotRoutes(a, s.bots, self._uploads),
            KnowledgeRoutes(a, s.knowledge, self._uploads),
            RequestLogRoutes(a, s.request_log),
            IpIntelRoutes(a, self._ip_intel),
            BanRoutes(a, s.bans),
            ProviderRoutes(a, s.providers, s.prices),
            AdminRoutes(a, self._accounts),
            SettingsRoutes(a, s.settings, s.overview, self._accounts),
            RemoteAccessRoutes(a, self._remote, self._cookies, self._client_ip),
            PlaygroundRoutes(a, s.playground, s.test_lab),
            CostRoutes(a, s.cost),
        ]
        for group in groups:
            protected.include_router(group.router)

        public = APIRouter(prefix=API_PREFIX)
        public.include_router(auth_routes.public_router)
        app.include_router(public)
        app.include_router(protected)
        app.add_api_route("/healthz", self._healthz, methods=["GET"], include_in_schema=False)
        return app

    def _add_middleware(self, app: FastAPI) -> None:
        # Added innermost first: the last one added runs first.
        app.add_middleware(BodyLimitMiddleware)
        # Access from the environment or the saved settings, and the console route rules.
        app.add_middleware(
            RemoteAccessMiddleware,
            settings=self._remote_settings,
            verifiers=AccessVerifiers(self._s.clock, self._s.jwks),
            client_ip=self._client_ip,
        )
        app.add_middleware(RequestContextMiddleware)

    @asynccontextmanager
    async def _lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(self._uploads.prepare)
        await self._bootstrap.ensure_first_admin()
        # Read the remote access settings once now, so the log says at startup
        # whether the console domain is open because of the environment.
        await self._remote_settings.current()
        try:
            yield
        finally:
            for close in self._closers:
                await close()

    @staticmethod
    async def _healthz() -> dict[str, str]:
        return {"status": "ok"}
