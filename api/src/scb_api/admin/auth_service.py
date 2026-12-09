"""Login flow, TOTP enrolment and admin account management."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from .config import AdminConfig
from .errors import (
    BadRequest,
    Conflict,
    InvalidCode,
    InvalidCredentials,
    NotFound,
    Unauthenticated,
)
from .ports import AdminDirectory, AdminRecord
from .schemas.auth import AdminOut, AdminUpdate, TotpSetupOut
from .security.passwords import PasswordHasher
from .security.sessions import PendingLogin, SessionManager
from .security.throttle import LoginThrottle
from .security.totp import TotpService

log = logging.getLogger(__name__)


def admin_out(record: AdminRecord) -> AdminOut:
    return AdminOut(
        id=record.id,
        email=record.email,
        is_active=record.is_active,
        totp_enrolled=record.totp_secret_sealed is not None,
        created_at=record.created_at,
    )


@dataclass
class LoginOutcome:
    pending_token: str
    status: str


@dataclass
class VerifiedLogin:
    admin: AdminRecord
    session_token: str


class AuthService:
    """Password step, TOTP step, logout and password change."""

    def __init__(
        self,
        directory: AdminDirectory,
        hasher: PasswordHasher,
        totp: TotpService,
        sessions: SessionManager,
        throttle: LoginThrottle,
    ) -> None:
        self._directory = directory
        self._hasher = hasher
        self._totp = totp
        self._sessions = sessions
        self._throttle = throttle

    async def login(self, email: str, password: str, ip: str | None) -> LoginOutcome:
        ip_key = ip or "unknown"
        email = email.strip().lower()
        await self._throttle.check(ip_key, email)
        admin = await self._directory.find_by_email(email)
        # Always runs a full hash check so unknown emails cost the same time.
        password_ok = self._hasher.verify(admin.password_hash if admin else None, password)
        if admin is None or not admin.is_active or not password_ok:
            await self._throttle.record_failure(ip_key, email)
            raise InvalidCredentials()
        await self._throttle.clear(ip_key, email)
        if self._hasher.needs_rehash(admin.password_hash):
            await self._directory.set_password_hash(admin.id, self._hasher.hash(password))
        token = await self._sessions.begin_pending(admin.id)
        status = "totp_required" if admin.totp_secret_sealed else "totp_setup_required"
        return LoginOutcome(token, status)

    async def start_totp_setup(self, token: str, pending: PendingLogin) -> TotpSetupOut:
        admin = await self._active_admin(pending.admin_id)
        if admin.totp_secret_sealed is not None:
            raise Conflict("Two-factor sign-in is already set up.")
        await self._throttle.check_totp(admin.id)
        secret = self._totp.new_secret()
        await self._sessions.store_pending(token, PendingLogin(admin.id, secret))
        return TotpSetupOut(secret=secret, otpauth_uri=self._totp.uri(secret, admin.email))

    async def verify_totp(
        self, token: str, pending: PendingLogin, code: str, ip: str | None, user_agent: str | None
    ) -> VerifiedLogin:
        admin = await self._active_admin(pending.admin_id)
        await self._throttle.check_totp(admin.id)
        enrolling = admin.totp_secret_sealed is None
        if enrolling:
            if pending.setup_secret is None:
                raise BadRequest("Start two-factor setup first.")
            secret = pending.setup_secret
        else:
            assert admin.totp_secret_sealed is not None
            secret = self._totp.open(admin.id, admin.totp_secret_sealed)
        # Per admin first: a fresh pending login must not reset the guess budget.
        await self._throttle.count_totp_attempt(admin.id)
        await self._sessions.count_attempt(token)
        if not await self._totp.verify(admin.id, secret, code):
            raise InvalidCode()
        await self._throttle.clear_totp(admin.id)
        if enrolling:
            await self._directory.set_totp_secret(admin.id, self._totp.seal(admin.id, secret))
        await self._sessions.drop_pending(token)
        session_token = await self._sessions.create_session(admin.id, ip, user_agent)
        return VerifiedLogin(admin, session_token)

    async def change_password(
        self, admin: AdminRecord, current: str, new: str, session_token: str
    ) -> None:
        if not self._hasher.verify(admin.password_hash, current):
            raise InvalidCredentials()
        await self._directory.set_password_hash(admin.id, self._hasher.hash(new))
        await self._sessions.revoke_all(admin.id, keep_token=session_token)

    async def _active_admin(self, admin_id: UUID) -> AdminRecord:
        admin = await self._directory.get(admin_id)
        if admin is None or not admin.is_active:
            raise Unauthenticated()
        return admin


class AdminAccountService:
    """Create, disable, reset and delete admin accounts."""

    def __init__(
        self, directory: AdminDirectory, hasher: PasswordHasher, sessions: SessionManager
    ) -> None:
        self._directory = directory
        self._hasher = hasher
        self._sessions = sessions

    async def list(self) -> list[AdminOut]:
        return [admin_out(a) for a in await self._directory.list()]

    async def create(self, email: str, password: str) -> AdminOut:
        email = email.strip().lower()
        if await self._directory.find_by_email(email):
            raise Conflict("An admin with this email already exists.")
        return admin_out(await self._directory.create(email, self._hasher.hash(password)))

    async def update(self, actor: AdminRecord, admin_id: UUID, body: AdminUpdate) -> AdminOut:
        target = await self._get(admin_id)
        if body.is_active is False and target.is_active:
            await self._guard_removal(actor, target, "deactivate")
            await self._directory.set_active(admin_id, False)
            await self._sessions.revoke_all(admin_id)
        elif body.is_active is True and not target.is_active:
            await self._directory.set_active(admin_id, True)
        if body.password is not None:
            await self._directory.set_password_hash(admin_id, self._hasher.hash(body.password))
            await self._sessions.revoke_all(admin_id)
        return admin_out(await self._get(admin_id))

    async def reset_totp(self, admin_id: UUID) -> None:
        await self._get(admin_id)
        await self._directory.set_totp_secret(admin_id, None)
        await self._sessions.revoke_all(admin_id)

    async def delete(self, actor: AdminRecord, admin_id: UUID) -> None:
        target = await self._get(admin_id)
        await self._guard_removal(actor, target, "delete")
        await self._sessions.revoke_all(admin_id)
        await self._directory.delete(admin_id)

    async def _get(self, admin_id: UUID) -> AdminRecord:
        admin = await self._directory.get(admin_id)
        if admin is None:
            raise NotFound("Admin not found.")
        return admin

    async def _guard_removal(self, actor: AdminRecord, target: AdminRecord, verb: str) -> None:
        if actor.id == target.id:
            raise Conflict(f"You cannot {verb} your own account.")
        if target.is_active and await self._directory.count_active() <= 1:
            raise Conflict(f"You cannot {verb} the last active admin.")


class AdminBootstrapper:
    """Creates the first admin from the environment when there are none."""

    def __init__(
        self, config: AdminConfig, directory: AdminDirectory, hasher: PasswordHasher
    ) -> None:
        self._config = config
        self._directory = directory
        self._hasher = hasher

    async def ensure_first_admin(self) -> bool:
        email, password = self._config.bootstrap_email, self._config.bootstrap_password
        if not email or password is None or await self._directory.count() > 0:
            return False
        await self._directory.create(
            email.strip().lower(), self._hasher.hash(password.get_secret_value())
        )
        log.info("created the first admin from the environment")
        return True
