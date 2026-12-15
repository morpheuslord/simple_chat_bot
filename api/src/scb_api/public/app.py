"""Assembly of the internet-facing FastAPI app."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from scb_api.public.assets import StaticAssetController
from scb_api.public.chat import ChatController
from scb_api.public.embed import EmbedController
from scb_api.public.failures import CrashGuardMiddleware, FailureClassifier
from scb_api.public.gateway import PublicGateway
from scb_api.public.health import HealthController
from scb_api.public.media import KnowledgeImageSource, MediaController, MediaFiles
from scb_api.public.pages import PageRenderer
from scb_api.public.responder import Responder
from scb_api.public.robots import RobotsController
from scb_api.public.session import SessionController
from scb_api.security.challenges import ChallengeService
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.headers import ContentSecurityPolicy
from scb_api.security.middleware import (
    BodySizeLimitMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)
from scb_api.security.sessions import SessionService
from scb_api.security.turnstile import TurnstileVerifier
from scb_core.abuse import (
    AbuseGuard,
    BanService,
    ExemptionList,
    GatewayPolicy,
    GatewayPolicyStore,
    IdentityResolver,
    RateLimiter,
    ScoreKeeper,
    SignalLog,
)
from scb_core.bots import BotRepository
from scb_core.clock import Clock
from scb_core.crypto import KeyDerivation, SecretBox, SignedTokenCodec, SigningKeyRing
from scb_core.db import Database
from scb_core.pipeline.assembly import AnswerPipelineAssembly
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.settings import AppSettings, get_settings
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

type Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


class PublicApp:
    """Builds the public app from ready-made controllers.

    Only the routes of contract section 7 (plus the internal ``/healthz`` and ``/robots.txt``)
    are mounted. There are no docs or OpenAPI routes and no CORS headers.
    Unknown paths and wrong methods get an empty 404. Anything that crashes
    gets the same JSON error envelope as a refusal (an error code and the
    request id, no internals) and is logged with its traceback.
    """

    def __init__(
        self,
        gateway: PublicGateway,
        embed: EmbedController,
        session: SessionController,
        chat: ChatController,
        media: MediaController,
        assets: StaticAssetController,
        health: HealthController,
        robots: RobotsController,
        max_body_bytes: int,
    ) -> None:
        self._gateway = gateway
        self._routers = [c.router for c in (embed, session, chat, media, assets, health, robots)]
        self._max_body = max_body_bytes
        self._failures = FailureClassifier()

    def build(self, lifespan: Lifespan | None = None) -> FastAPI:
        app = FastAPI(
            docs_url=None,
            redoc_url=None,
            openapi_url=None,
            swagger_ui_oauth2_redirect_url=None,
            lifespan=lifespan,
        )
        for router in self._routers:
            app.include_router(router)
        app.add_exception_handler(GatewayRejection, self._on_rejection)  # type: ignore[arg-type]
        app.add_exception_handler(StarletteHTTPException, self._on_http_error)  # type: ignore[arg-type]
        app.add_exception_handler(RequestValidationError, self._on_validation_error)  # type: ignore[arg-type]
        app.add_exception_handler(Exception, self._on_crash)
        # Innermost first: the crash guard runs inside the id and header middleware.
        app.add_middleware(CrashGuardMiddleware, gateway=self._gateway, classifier=self._failures)
        app.add_middleware(BodySizeLimitMiddleware, max_bytes=self._max_body)
        app.add_middleware(SecurityHeadersMiddleware, csp=ContentSecurityPolicy())
        app.add_middleware(RequestIdMiddleware)
        return app

    async def _on_rejection(self, request: Request, exc: GatewayRejection) -> JSONResponse:
        return await self._gateway.reject(request, exc)

    async def _on_http_error(self, request: Request, exc: StarletteHTTPException) -> Response:
        status = 404 if exc.status_code in (404, 405) else exc.status_code
        return Response(status_code=status)

    async def _on_validation_error(
        self, request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return self._gateway.error_response(request, ErrorCode.BAD_REQUEST)

    async def _on_crash(self, request: Request, exc: Exception) -> JSONResponse:
        """Last resort, outside every middleware; the crash guard normally answers first."""
        failure = self._failures.classify(exc)
        logger.error(
            "unhandled error on %s (request %s)",
            request.url.path[:200],
            self._gateway.request_id(request),
            exc_info=exc,
        )
        return self._gateway.json_error(
            request, failure.error, failure.status, failure.retry_after_s
        )


class PublicAppFactory:
    """Wires the real services from settings into a PublicApp.

    The responder, the knowledge image source and the pipeline assembly can
    be injected (tests). Otherwise the real answer pipeline and image store
    are built from `AnswerPipelineAssembly`.
    """

    IP_HASH_LABEL = "scb/ip-hash/v1"
    STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

    def __init__(
        self,
        settings: AppSettings,
        *,
        responder: Responder | None = None,
        images: KnowledgeImageSource | None = None,
        assembly: AnswerPipelineAssembly | None = None,
        clock: Clock | None = None,
        http: httpx.AsyncClient | None = None,
        static_dir: Path | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or Clock()
        self._own_http = http is None
        self._http = http or httpx.AsyncClient()
        self._static_dir = static_dir or self.STATIC_DIR
        self.database = Database(settings.database_url)
        self.store = RedisStore(settings.redis_url)
        policies = GatewayPolicyStore(self.database, self._clock)
        self._log = RequestLog(self.database, self._clock)
        self._policies = policies
        self.bans = BanService(self.database, self.store, self._clock, policies, self._log)
        self.exemptions = ExemptionList(self.database, self.store)
        assembly = assembly or AnswerPipelineAssembly(
            settings, self.database, self.store, self._clock
        )
        self._responder: Responder = responder or assembly.pipeline()
        self._images: KnowledgeImageSource = images or assembly.images()
        self._usage = assembly.usage_writer()

    def create(self) -> FastAPI:
        settings, clock, database, store = self._settings, self._clock, self.database, self.store
        keys = KeyDerivation.from_settings(settings)
        codec = SignedTokenCodec(
            SigningKeyRing(database, SecretBox.from_key_derivation(keys), clock), clock
        )
        defaults = GatewayPolicy()
        guard = AbuseGuard(
            ScoreKeeper(store, clock),
            signals=SignalLog(store, clock),
            bans=self.bans,
            exemptions=self.exemptions,
            policies=self._policies,
            store=store,
            clock=clock,
        )
        origins = {f"https://{settings.chat_domain}"}
        if not settings.is_production:
            origins.add(f"http://{settings.chat_domain}")
        gateway = PublicGateway(
            IdentityResolver(keys.derive(self.IP_HASH_LABEL), settings.public_trusted_proxies),
            guard,
            RateLimiter(store, clock),
            self._log,
            self._policies,
            clock,
            frozenset(origins),
        )
        local = not settings.is_production
        bots = BotRepository(database)
        sessions = SessionService(store, clock)
        assets = StaticAssetController(self._static_dir)
        turnstile = TurnstileVerifier(
            self._http,
            settings.turnstile_secret_key,
            settings.chat_domain,
            defaults.turnstile_timeout_s,
        )
        media = MediaFiles(database, settings.media_dir)
        public = PublicApp(
            gateway,
            EmbedController(
                gateway,
                bots,
                codec,
                PageRenderer(ContentSecurityPolicy(), assets.version()),
                settings.turnstile_site_key or "",
                local,
            ),
            SessionController(
                gateway, bots, codec, ChallengeService(store, clock), sessions, turnstile, local
            ),
            ChatController(
                gateway, bots, codec, sessions, self._responder, self._images, local, self._usage
            ),
            MediaController(gateway, bots, codec, sessions, media, self._images),
            assets,
            HealthController([store.ping, self._database_ok]),
            RobotsController(),
            defaults.max_body_bytes,
        )
        return public.build(lifespan=self._lifespan)

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        await self.bans.rebuild_mirror()
        await self.exemptions.rebuild_mirror()
        try:
            yield
        finally:
            if self._own_http:
                await self._http.aclose()
            await self.store.close()
            await self.database.dispose()

    async def _database_ok(self) -> bool:
        async with self.database.session() as session:
            return bool(await session.scalar(text("SELECT 1")))


def create_public_app(settings: AppSettings | None = None) -> FastAPI:
    """The internet-facing app, configured from the environment."""
    return PublicAppFactory(settings or get_settings()).create()
