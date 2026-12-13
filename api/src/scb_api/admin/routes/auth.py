"""Login, TOTP (or skipping it), session info, logout, password change, own two-factor,
recovery codes and the caller's own sessions."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from ..auth_service import AuthService, VerifiedLogin
from ..config import AdminConfig
from ..errors import InvalidCode, InvalidCredentials, NotFound, RateLimited, TotpRequired
from ..ports import AdminRecord
from ..schemas.auth import (
    AdminSessionList,
    AdminSessionOut,
    LoginCodeRequest,
    LoginRequest,
    LoginResponse,
    PasswordChange,
    RecoveryCodesOut,
    RevokedOut,
    SessionOut,
    TotpCodeRequest,
    TotpSetupOut,
)
from ..security.audit import AuditRecorder
from ..security.cookies import CookiePolicy
from ..security.devices import device_label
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
        r.add_api_route(
            "/auth/totp/recovery-codes",
            self.new_recovery_codes,
            methods=["POST"],
            response_model=RecoveryCodesOut,
        )
        r.add_api_route(
            "/auth/sessions", self.list_sessions, methods=["GET"], response_model=AdminSessionList
        )
        # Registered before /auth/sessions/{session_id}, which would otherwise catch it.
        r.add_api_route(
            "/auth/sessions/revoke-others",
            self.revoke_other_sessions,
            methods=["POST"],
            response_model=RevokedOut,
        )
        r.add_api_route(
            "/auth/sessions/{session_id}", self.revoke_session, methods=["DELETE"], status_code=204
        )

    def _set_csrf(self, response: Response, request: Request, token: str, max_age: int) -> None:
        self._cookies.set(response, request, "csrf", token, max_age)

    async def _session_out(
        self,
        request: Request,
        admin: AdminRecord,
        token: str,
        recovery_codes: list[str] | None = None,
    ) -> SessionOut:
        return SessionOut(
            admin=await self._auth.describe(admin),
            csrf_token=self._sessions.csrf_for(token, "session"),
            insecure_transport=self._cookies.insecure_transport(request),
            recovery_codes_left=await self._auth.recovery_codes_left(admin),
            recovery_codes=recovery_codes,
        )

    async def _start_session(
        self, request: Request, response: Response, login: VerifiedLogin
    ) -> SessionOut:
        """Swap the pending cookie for the session cookie and its CSRF token."""
        ttl = self._config.session_ttl_s
        self._cookies.set(response, request, "session", login.session_token, ttl)
        self._cookies.clear(response, request, "pending")
        out = await self._session_out(
            request, login.admin, login.session_token, login.recovery_codes
        )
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
        self, body: LoginCodeRequest, request: Request, response: Response
    ) -> SessionOut:
        login = await self._audited_code_step(
            request,
            self._auth.verify_totp(
                request.state.pending_token,
                request.state.pending,
                body.code,
                self._client_ip.of(request),
                request.headers.get("user-agent"),
                self._client_ip.route_of(request),
            ),
        )
        if login.enrolled_now:
            await self._audit.record(request, "auth.totp_enrolled", admin=login.admin)
        if login.recovery_codes:
            await self._audit.record(
                request,
                "auth.recovery_codes_new",
                admin=login.admin,
                count=len(login.recovery_codes),
            )
        if login.used_recovery_code:
            left = await self._auth.recovery_codes_left(login.admin)
            await self._audit.record(
                request, "auth.recovery_code_used", admin=login.admin, remaining=left
            )
        await self._audit.record(request, "auth.login", admin=login.admin)
        return await self._start_session(request, response, login)

    async def totp_skip(self, request: Request, response: Response) -> SessionOut:
        try:
            login = await self._auth.skip_totp(
                request.state.pending_token,
                request.state.pending,
                self._client_ip.of(request),
                request.headers.get("user-agent"),
                self._client_ip.route_of(request),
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
        try:
            await self._auth.change_password(admin, body.current_password, body.new_password, token)
        except InvalidCredentials:
            await self._audit.record(request, "auth.password_failed")
            raise
        except RateLimited:
            await self._audit.record(request, "auth.password_locked")
            raise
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
        done = await self._audited_code_step(
            request, self._auth.confirm_enrolment(request.state.admin, token, body.code)
        )
        await self._audit.record(request, "auth.totp_enrolled")
        if done.recovery_codes:
            await self._audit.record(
                request, "auth.recovery_codes_new", count=len(done.recovery_codes)
            )
        return await self._session_out(request, done.admin, token, done.recovery_codes)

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

    async def new_recovery_codes(self, body: TotpCodeRequest, request: Request) -> RecoveryCodesOut:
        _, token = request.state.csrf_source
        codes = await self._audited_code_step(
            request, self._auth.new_recovery_codes(request.state.admin, token, body.code)
        )
        await self._audit.record(request, "auth.recovery_codes_new", count=len(codes))
        return RecoveryCodesOut(codes=codes)

    async def list_sessions(self, request: Request) -> AdminSessionList:
        admin: AdminRecord = request.state.admin
        _, token = request.state.csrf_source
        current = self._sessions.hash_token(token)
        records = await self._sessions.list_sessions(admin.id)
        items = [
            AdminSessionOut(
                id=r.id,
                current=r.token_hash == current,
                device=device_label(r.user_agent),
                ip=r.ip,
                user_agent=r.user_agent,
                route="console" if r.route == "console" else "local",
                created_at=r.created_at,
                last_seen_at=r.last_seen_at,
                expires_at=r.expires_at,
            )
            for r in records
        ]
        # The session in use first, then by most recent activity.
        items.sort(key=lambda item: (not item.current, -item.last_seen_at.timestamp()))
        return AdminSessionList(
            items=items,
            idle_timeout_s=self._config.session_idle_ttl_s,
            absolute_timeout_s=self._config.session_ttl_s,
        )

    async def revoke_session(self, session_id: UUID, request: Request) -> Response:
        """End one of the caller's own sessions. Ending the current one signs them out."""
        admin: AdminRecord = request.state.admin
        _, token = request.state.csrf_source
        mine = await self._sessions.record_for(token)
        is_current = mine is not None and mine.id == session_id
        if not await self._sessions.revoke_by_id(admin.id, session_id):
            raise NotFound("Session not found.")
        await self._audit.record(
            request, "auth.session_revoked", session_id=session_id, current=is_current
        )
        out = Response(status_code=204)
        if is_current:
            self._cookies.clear(out, request, "session", "pending", "csrf")
        return out

    async def revoke_other_sessions(self, request: Request) -> RevokedOut:
        admin: AdminRecord = request.state.admin
        _, token = request.state.csrf_source
        revoked = await self._sessions.revoke_all(admin.id, keep_token=token)
        await self._audit.record(request, "auth.sessions_revoked", revoked=revoked)
        return RevokedOut(revoked=revoked)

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
