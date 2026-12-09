"""Assembly of the internet-facing FastAPI app."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from scb_api.public.assets import StaticAssetController
from scb_api.public.chat import ChatController
from scb_api.public.embed import EmbedController
from scb_api.public.gateway import PublicGateway
from scb_api.public.health import HealthController
from scb_api.public.session import SessionController
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.headers import ContentSecurityPolicy
from scb_api.security.middleware import (
    BodySizeLimitMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class PublicApp:
    """Builds the public app from ready-made controllers.

    Only the routes of contract section 7 (plus the internal ``/healthz``)
    are mounted. There are no docs or OpenAPI routes and no CORS headers.
    Unknown paths and wrong methods get an empty 404.
    """

    def __init__(
        self,
        gateway: PublicGateway,
        embed: EmbedController,
        session: SessionController,
        chat: ChatController,
        assets: StaticAssetController,
        health: HealthController,
        max_body_bytes: int,
        extra_routers: tuple[object, ...] = (),
    ) -> None:
        self._gateway = gateway
        self._controllers = (embed, session, chat, assets, health, *extra_routers)
        self._max_body = max_body_bytes

    def build(self, app: FastAPI | None = None) -> FastAPI:
        app = app or FastAPI(
            docs_url=None, redoc_url=None, openapi_url=None, swagger_ui_oauth2_redirect_url=None
        )
        for controller in self._controllers:
            app.include_router(controller.router)  # type: ignore[attr-defined]
        app.add_exception_handler(GatewayRejection, self._on_rejection)  # type: ignore[arg-type]
        app.add_exception_handler(StarletteHTTPException, self._on_http_error)  # type: ignore[arg-type]
        app.add_exception_handler(RequestValidationError, self._on_validation_error)  # type: ignore[arg-type]
        app.add_exception_handler(Exception, self._on_crash)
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
        logger.error("unhandled error on %s", request.url.path, exc_info=exc)
        return self._gateway.error_response(request, ErrorCode.UNAVAILABLE)
