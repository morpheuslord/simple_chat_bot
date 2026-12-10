"""Login, TOTP (or skipping it), session info, logout, password change, own two-factor."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TypeVar

from fastapi import APIRouter, Depends, Request, Response

from ..auth_service import AuthService, VerifiedLogin
from ..config import AdminConfig
from ..errors import InvalidCode, InvalidCredentials, RateLimited, TotpRequired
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

T = TypeVar("T")


class AuthRoutes(RouteGroup):
    """`public_router` holds the pre-session steps; `router` needs a session.

    Two-factor for a signed-in user (`/auth/totp/enrol...`, `/auth/totp/disable`)
    lives on `router`, so it needs the session and its CSRF token like any
    other change, and is throttled per admin like the login code.
    """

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
        for path, handler, model in (
            ("/totp/setup", self.totp_setup, TotpSetupOut),
            ("/totp/verify", self.totp_verify, SessionOut),
            ("/totp/skip", self.totp_skip, SessionOut),
        ):
            self.public_router.add_api_route(
                path, handler, methods=["POST"], response_model=model, dependencies=pending
            )
        r = self.router
        r.add_api_route("/auth/me", self.me, methods=["GET"], response_model=SessionOut)
        r.add_api_route("/auth/logout", self.logout, methods=["POST"], status_code=204)
        r.add_api_route("/auth/password", self.change_password, methods=["POST"], status_code=204)
        r.add_api_route(
            "/auth/totp/enrol", self.enrol_start, methods=["POST"], response_model=TotpSetupOut
        )
        r.add_api_route(
            "/auth/totp/enrol/confirm",
            self.enrol_confirm,
            methods=["POST"],
            response_model=SessionOut,
        )
        r.add_api_route(
            "/auth/totp/disable", self.totp_disable, methods=["POST"], response_model=SessionOut
        )

    def _set_csrf(self, response: Response, request: Request, token: str, max_age: int) -> None:
        self._cookies.set(response, request, "csrf", token, max_age)

    async def _session_out(self, request: Request, admin: AdminRecord, token: str) -> SessionOut:
        return SessionOut(
            admin=await self._auth.describe(admin),
            csrf_token=self._sessions.csrf_for(token, "session"),
            insecure_transport=self._cookies.insecure_transport(request),
        )

    async def _start_session(
        self, request: Request, response: Response, login: VerifiedLogin
    ) -> SessionOut:
        """Swap the pending cookie for the session cookie and its CSRF token."""
        ttl = self._config.session_ttl_s
        self._cookies.set(response, request, "session", login.session_token, ttl)
        self._cookies.clear(response, request, "pending")
        out = await self._session_out(request, login.admin, login.session_token)
        self._set_csrf(response, request, out.csrf_token, ttl)
        return out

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
            return await self._auth.start_totp_setup(pending.admin_id, request.state.pending_token)
        except RateLimited:
            await self._audit.record(request, "auth.totp_locked")
            raise

    async def totp_verify(
        self, body: TotpCodeRequest, request: Request, response: Response
    ) -> SessionOut:
        login = await self._audited_code_step(
            request,
            self._auth.verify_totp(
                request.state.pending_token,
                request.state.pending,
                body.code,
                self._client_ip.of(request),
                request.headers.get("user-agent"),
            ),
        )
        if login.enrolled_now:
            await self._audit.record(request, "auth.totp_enrolled", admin=login.admin)
        await self._audit.record(request, "auth.login", admin=login.admin)
        return await self._start_session(request, response, login)

    async def totp_skip(self, request: Request, response: Response) -> SessionOut:
        try:
            login = await self._auth.skip_totp(
                request.state.pending_token,
                request.state.pending,
                self._client_ip.of(request),
                request.headers.get("user-agent"),
            )
        except TotpRequired:
            await self._audit.record(request, "auth.totp_skip_refused")
            raise
        await self._audit.record(request, "auth.totp_skipped", admin=login.admin)
        await self._audit.record(request, "auth.login", admin=login.admin)
        return await self._start_session(request, response, login)

    async def me(self, request: Request) -> SessionOut:
        _, token = request.state.csrf_source
        return await self._session_out(request, request.state.admin, token)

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

    async def enrol_start(self, request: Request) -> TotpSetupOut:
        admin: AdminRecord = request.state.admin
        _, token = request.state.csrf_source
        try:
            return await self._auth.start_totp_setup(admin.id, token, SessionManager.ENROL)
        except RateLimited:
            await self._audit.record(request, "auth.totp_locked")
            raise

    async def enrol_confirm(self, body: TotpCodeRequest, request: Request) -> SessionOut:
        _, token = request.state.csrf_source
        admin = await self._audited_code_step(
            request, self._auth.confirm_enrolment(request.state.admin, token, body.code)
        )
        await self._audit.record(request, "auth.totp_enrolled")
        return await self._session_out(request, admin, token)

    async def totp_disable(self, body: TotpCodeRequest, request: Request) -> SessionOut:
        _, token = request.state.csrf_source
        try:
            admin = await self._audited_code_step(
                request, self._auth.disable_totp(request.state.admin, token, body.code)
            )
        except TotpRequired:
            await self._audit.record(request, "auth.totp_disable_refused")
            raise
        await self._audit.record(request, "auth.totp_disabled")
        return await self._session_out(request, admin, token)

    async def _audited_code_step(self, request: Request, step: Awaitable[T]) -> T:
        """Run one step that checks a code, recording wrong codes and lockouts."""
        try:
            return await step
        except InvalidCode:
            await self._audit.record(request, "auth.totp_failed")
            raise
        except RateLimited:
            await self._audit.record(request, "auth.totp_locked")
            raise
