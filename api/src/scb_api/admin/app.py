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
    CostService,
    EphemeralStore,
    KnowledgeService,
    LabService,
    OverviewService,
    PlaygroundService,
    PriceService,
    ProviderService,
    RequestLogService,
    Sealer,
    SessionStore,
    SettingsService,
)
from .routes.auth import AuthRoutes
from .routes.bots import BotRoutes
from .routes.gateway import BanRoutes, RequestLogRoutes
from .routes.knowledge import KnowledgeRoutes
from .routes.lab import CostRoutes, PlaygroundRoutes
from .routes.providers import ProviderRoutes
from .routes.system import AdminRoutes, SettingsRoutes
from .security.audit import AuditRecorder
from .security.cloudflare import (
    CloudflareAccessMiddleware,
    CloudflareAccessVerifier,
    HttpJwksSource,
    JwksSource,
)
from .security.cookies import CookiePolicy
from .security.guard import AuthGuard, ClientIp
from .security.limits import BodyLimitMiddleware
from .security.passwords import PasswordHasher
from .security.sessions import SessionManager
from .security.throttle import LoginThrottle
from .security.totp import TotpPolicy, TotpService
from .security.uploads import UploadValidator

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
        self._cookies = CookiePolicy(config)
        self._client_ip = ClientIp(config)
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
        self._auth = AuthService(
            services.directory,
            hasher,
            self._totp,
            self._sessions,
            LoginThrottle(config, services.ephemeral),
            totp_policy,
            _TempRecovery(config),
        )
        self._accounts = AdminAccountService(
            services.directory, hasher, self._sessions, totp_policy
        )
        self._bootstrap = AdminBootstrapper(config, services.directory, hasher)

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
            BanRoutes(a, s.bans),
            ProviderRoutes(a, s.providers, s.prices),
            AdminRoutes(a, self._accounts),
            SettingsRoutes(a, s.settings, s.overview, self._accounts),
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
        if self._config.cloudflare_access_enabled:
            assert self._config.cf_access_team_domain and self._config.cf_access_aud
            team = self._config.cf_access_team_domain
            domain = team if "." in team else f"{team}.cloudflareaccess.com"
            keys = self._s.jwks or HttpJwksSource(domain, self._s.clock)
            verifier = CloudflareAccessVerifier(domain, self._config.cf_access_aud, keys)
            app.add_middleware(CloudflareAccessMiddleware, verifier=verifier)
        app.add_middleware(RequestContextMiddleware)

    @asynccontextmanager
    async def _lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(self._uploads.prepare)
        await self._bootstrap.ensure_first_admin()
        try:
            yield
        finally:
            for close in self._closers:
                await close()

    @staticmethod
    async def _healthz() -> dict[str, str]:
        return {"status": "ok"}


# TEMP LOCAL SHIM (api-sessions agent, not committed)
from .security.recovery import RecoveryCodes as _RC  # noqa: E402


class _MemCodes:
    def __init__(self) -> None:
        self.rows: dict[object, set[str]] = {}

    async def replace(self, admin_id, code_hashes):  # type: ignore[no-untyped-def]
        self.rows[admin_id] = set(code_hashes)

    async def consume(self, admin_id, code_hash):  # type: ignore[no-untyped-def]
        s = self.rows.get(admin_id, set())
        if code_hash in s:
            s.discard(code_hash)
            return True
        return False

    async def count(self, admin_id):  # type: ignore[no-untyped-def]
        return len(self.rows.get(admin_id, set()))

    async def clear(self, admin_id):  # type: ignore[no-untyped-def]
        self.rows.pop(admin_id, None)


def _TempRecovery(config):  # type: ignore[no-untyped-def]  # noqa: N802
    return _RC(_RC.key_from(config.csrf_key), _MemCodes())
