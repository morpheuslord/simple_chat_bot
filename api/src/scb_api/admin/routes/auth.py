"""Login, TOTP, session info, logout, password change."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..auth_service import AuthService, admin_out
from ..config import AdminConfig
from ..errors import InvalidCode, InvalidCredentials, RateLimited
from ..ports import AdminRecord
from ..schemas.auth import (
    LoginRequest,
    LoginResponse,
    PasswordChange,
    SessionOut,
    TotpCodeRequest,
    TotpSetupOut,
)
from ..security.audit import AuditRecorder
from ..security.cookies import CookiePolicy
from ..security.guard import AuthGuard, ClientIp
from ..security.sessions import PendingLogin, SessionManager
from .base import RouteGroup


class AuthRoutes(RouteGroup):
    """`public_router` holds the pre-session steps; `router` needs a session."""

    area = None  # the caller's own account: every signed-in user

    def __init__(
        self,
        audit: AuditRecorder,
        config: AdminConfig,
        auth: AuthService,
        guard: AuthGuard,
        cookies: CookiePolicy,
        sessions: SessionManager,
        client_ip: ClientIp,
    ) -> None:
        super().__init__(audit)
        self._config = config
        self._auth = auth
        self._cookies = cookies
        self._sessions = sessions
        self._client_ip = client_ip

        self.public_router = APIRouter(prefix="/auth")
        self.public_router.add_api_route(
            "/login", self.login, methods=["POST"], response_model=LoginResponse
        )
        pending = [Depends(guard.require_pending), Depends(guard.csrf_protect)]
        self.public_router.add_api_route(
            "/totp/setup",
            self.totp_setup,
            methods=["POST"],
            response_model=TotpSetupOut,
            dependencies=pending,
        )
        self.public_router.add_api_route(
            "/totp/verify",
            self.totp_verify,
            methods=["POST"],
            response_model=SessionOut,
            dependencies=pending,
        )
        self.router.add_api_route("/auth/me", self.me, methods=["GET"], response_model=SessionOut)
        self.router.add_api_route("/auth/logout", self.logout, methods=["POST"], status_code=204)
        self.router.add_api_route(
            "/auth/password", self.change_password, methods=["POST"], status_code=204
        )

    def _set_csrf(self, response: Response, request: Request, token: str, max_age: int) -> None:
        self._cookies.set(response, request, "csrf", token, max_age)

    async def login(
        self, body: LoginRequest, request: Request, response: Response
    ) -> LoginResponse:
        try:
            outcome = await self._auth.login(body.email, body.password, self._client_ip.of(request))
        except InvalidCredentials:
            await self._audit.record(request, "auth.login_failed")
            raise
        ttl = self._config.pending_ttl_s
        self._cookies.set(response, request, "pending", outcome.pending_token, ttl)
        csrf = self._sessions.csrf_for(outcome.pending_token, "pending")
        self._set_csrf(response, request, csrf, ttl)
        return LoginResponse(
            status=outcome.status,
            csrf_token=csrf,
            insecure_transport=self._cookies.insecure_transport(request),
        )

    async def totp_setup(self, request: Request) -> TotpSetupOut:
        pending: PendingLogin = request.state.pending
        try:
            return await self._auth.start_totp_setup(request.state.pending_token, pending)
        except RateLimited:
            await self._audit.record(request, "auth.totp_locked")
            raise

    async def totp_verify(
        self, body: TotpCodeRequest, request: Request, response: Response
    ) -> SessionOut:
        try:
            login = await self._auth.verify_totp(
                request.state.pending_token,
                request.state.pending,
                body.code,
                self._client_ip.of(request),
                request.headers.get("user-agent"),
            )
        except InvalidCode:
            await self._audit.record(request, "auth.totp_failed")
            raise
        except RateLimited:
            await self._audit.record(request, "auth.totp_locked")
            raise
        ttl = self._config.session_ttl_s
        self._cookies.set(response, request, "session", login.session_token, ttl)
        self._cookies.clear(response, request, "pending")
        csrf = self._sessions.csrf_for(login.session_token, "session")
        self._set_csrf(response, request, csrf, ttl)
        await self._audit.record(request, "auth.login", admin=login.admin)
        return SessionOut(
            admin=admin_out(login.admin),
            csrf_token=csrf,
            insecure_transport=self._cookies.insecure_transport(request),
        )

    async def me(self, request: Request) -> SessionOut:
        _, token = request.state.csrf_source
        return SessionOut(
            admin=admin_out(request.state.admin),
            csrf_token=self._sessions.csrf_for(token, "session"),
            insecure_transport=self._cookies.insecure_transport(request),
        )

    async def logout(self, request: Request, response: Response) -> Response:
        _, token = request.state.csrf_source
        await self._sessions.revoke(token)
        await self._audit.record(request, "auth.logout")
        out = Response(status_code=204)
        self._cookies.clear(out, request, "session", "pending", "csrf")
        return out

    async def change_password(self, body: PasswordChange, request: Request) -> None:
        admin: AdminRecord = request.state.admin
        _, token = request.state.csrf_source
        await self._auth.change_password(admin, body.current_password, body.new_password, token)
        await self._audit.record(request, "auth.password_changed")
