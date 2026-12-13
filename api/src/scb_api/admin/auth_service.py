"""Login flow, TOTP enrolment and admin account management."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from scb_core.db.enums import AdminRole

from .config import AdminConfig
from .errors import (
    BadRequest,
    Conflict,
    Forbidden,
    InvalidCode,
    InvalidCredentials,
    NotFound,
    TotpRequired,
    Unauthenticated,
    Unavailable,
    ValidationFailed,
)
from .ports import AdminDirectory, AdminRecord
from .schemas.auth import AdminCreate, AdminOut, AdminUpdate, TotpSetupOut
from .security.access import AccessPolicy
from .security.passwords import PasswordHasher
from .security.recovery import RecoveryCodes
from .security.sessions import PendingLogin, SessionManager
from .security.throttle import LoginThrottle
from .security.totp import TotpPolicy, TotpService

log = logging.getLogger(__name__)


def admin_out(record: AdminRecord, totp_required_for_all: bool) -> AdminOut:
    """The API view of an admin; the install-wide two-factor switch fills `totp_enforced`."""
    return AdminOut(
        id=record.id,
        email=record.email,
        is_active=record.is_active,
        role=record.role,
        permissions=AccessPolicy.of(record),
        totp_enrolled=record.totp_secret_sealed is not None,
        totp_required=record.totp_required,
        totp_enforced=record.totp_required or totp_required_for_all,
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
    enrolled_now: bool = False  # the code also finished setting up two-factor
    used_recovery_code: bool = False
    # A first set of recovery codes, made when this login finished setting up two-factor.
    recovery_codes: list[str] | None = None


@dataclass
class Enrolment:
    """A signed-in user's finished two-factor setup and their first recovery codes."""

    admin: AdminRecord
    recovery_codes: list[str] | None


class AuthService:
    """Password step, two-factor step (or skipping it), logout and password change.

    After the password the login waits in a pending state. From there an
    enrolled admin must give a code; anyone else sets up two-factor, or skips
    it when TotpPolicy says they may. Skipping is checked again here and never
    trusts what the login step said, because the rules can change in between.
    Signed-in users can also set up two-factor later, or turn it off when it
    is not required of them.

    Setting up two-factor also issues a first set of recovery codes. An
    enrolled admin may give one of them instead of a TOTP code at the login
    step; it is counted against the same two-factor lockout. Without a
    recovery code store (`recovery` is None) no codes are issued or accepted.
    """

    def __init__(
        self,
        directory: AdminDirectory,
        hasher: PasswordHasher,
        totp: TotpService,
        sessions: SessionManager,
        throttle: LoginThrottle,
        policy: TotpPolicy,
        recovery: RecoveryCodes | None = None,
    ) -> None:
        self._directory = directory
        self._hasher = hasher
        self._totp = totp
        self._sessions = sessions
        self._throttle = throttle
        self._policy = policy
        self._recovery = recovery

    async def login(self, email: str, password: str, ip: str | None) -> LoginOutcome:
        ip_key = ip or "unknown"
        email = email.strip().lower()
        # Counted before the password is checked, so parallel guesses cannot overshoot.
        await self._throttle.begin(ip_key, email)
        admin = await self._directory.find_by_email(email)
        # Always runs a full hash check so unknown emails cost the same time.
        password_ok = self._hasher.verify(admin.password_hash if admin else None, password)
        if admin is None or not admin.is_active or not password_ok:
            raise InvalidCredentials()
        await self._throttle.succeeded(ip_key, email)
        if self._hasher.needs_rehash(admin.password_hash):
            await self._directory.set_password_hash(admin.id, self._hasher.hash(password))
        token = await self._sessions.begin_pending(admin.id)
        if admin.totp_secret_sealed:
            status = "totp_required"
        elif await self._policy.required_for(admin):
            status = "totp_setup_required"
        else:
            status = "totp_setup_offered"
        return LoginOutcome(token, status)

    async def start_totp_setup(
        self, admin_id: UUID, token: str, purpose: str = SessionManager.LOGIN
    ) -> TotpSetupOut:
        """A new secret to scan, held against the pending login or the signed-in session."""
        admin = await self._active_admin(admin_id)
        if admin.totp_secret_sealed is not None:
            raise Conflict("Two-factor sign-in is already set up.")
        await self._throttle.check_totp(admin.id)
        secret = self._totp.new_secret()
        await self._sessions.store_pending(token, PendingLogin(admin.id, secret), purpose)
        return TotpSetupOut(secret=secret, otpauth_uri=self._totp.uri(secret, admin.email))

    async def verify_totp(
        self,
        token: str,
        pending: PendingLogin,
        code: str,
        ip: str | None,
        user_agent: str | None,
        route: str = "local",
    ) -> VerifiedLogin:
        """Finish a login with a TOTP code or, for an enrolled admin, a recovery code."""
        admin = await self._active_admin(pending.admin_id)
        enrolling = admin.totp_secret_sealed is None
        recovery = RecoveryCodes.looks_like(code)
        codes: list[str] | None = None
        if recovery:
            await self._check_recovery_code(admin, token, code)
        else:
            await self._check_code(admin, token, SessionManager.LOGIN, code, pending.setup_secret)
            if enrolling:
                codes = await self._first_recovery_codes(admin.id)
                # Reloaded so the record shows the secret that was just saved.
                admin = await self._active_admin(admin.id)
        session_token = await self._sessions.create_session(admin.id, ip, user_agent, route)
        return VerifiedLogin(
            admin,
            session_token,
            enrolled_now=enrolling and not recovery,
            used_recovery_code=recovery,
            recovery_codes=codes,
        )

    async def skip_totp(
        self,
        token: str,
        pending: PendingLogin,
        ip: str | None,
        user_agent: str | None,
        route: str = "local",
    ) -> VerifiedLogin:
        """Finish a login without two-factor, for someone who has none and need not have it."""
        admin = await self._active_admin(pending.admin_id)
        if admin.totp_secret_sealed is not None:
            raise TotpRequired("Two-factor sign-in is set up for this account. Enter your code.")
        if await self._policy.required_for(admin):
            raise TotpRequired("Two-factor sign-in is required for this account. Set it up first.")
        # Dropped before the session exists, so the same pending login cannot skip twice.
        await self._sessions.drop_pending(token)
        session_token = await self._sessions.create_session(admin.id, ip, user_agent, route)
        return VerifiedLogin(admin, session_token)

    async def confirm_enrolment(
        self, admin: AdminRecord, session_token: str, code: str
    ) -> Enrolment:
        """A signed-in user's first code; saves the secret from `start_totp_setup`."""
        if admin.totp_secret_sealed is not None:
            raise Conflict("Two-factor sign-in is already set up.")
        pending = await self._sessions.load_pending(session_token, SessionManager.ENROL)
        secret = pending.setup_secret if pending and pending.admin_id == admin.id else None
        await self._check_code(admin, session_token, SessionManager.ENROL, code, secret)
        codes = await self._first_recovery_codes(admin.id)
        await self._sessions.revoke_all(admin.id, keep_token=session_token)
        return Enrolment(await self._active_admin(admin.id), codes)

    async def disable_totp(self, admin: AdminRecord, session_token: str, code: str) -> AdminRecord:
        """Turn off the user's own two-factor, proven with a current code."""
        if admin.totp_secret_sealed is None:
            raise Conflict("Two-factor sign-in is not set up.")
        if await self._policy.required_for(admin):
            raise TotpRequired(
                "Two-factor sign-in is required for your account, so it cannot be turned off."
            )
        await self._check_code(admin, session_token, SessionManager.ENROL, code, None)
        await self._directory.set_totp_secret(admin.id, None)
        if self._recovery is not None:
            await self._recovery.clear(admin.id)
        await self._sessions.revoke_all(admin.id, keep_token=session_token)
        return await self._active_admin(admin.id)

    async def new_recovery_codes(
        self, admin: AdminRecord, session_token: str, code: str
    ) -> list[str]:
        """A fresh set of recovery codes (the old ones stop working), proven with a TOTP code."""
        if self._recovery is None:
            raise Unavailable("Recovery codes are not available.")
        if admin.totp_secret_sealed is None:
            raise Conflict("Set up two-factor sign-in first.")
        await self._check_code(admin, session_token, SessionManager.ENROL, code, None)
        return await self._recovery.issue(admin.id)

    async def recovery_codes_left(self, admin: AdminRecord) -> int:
        if self._recovery is None or admin.totp_secret_sealed is None:
            return 0
        return await self._recovery.left(admin.id)

    async def _first_recovery_codes(self, admin_id: UUID) -> list[str] | None:
        """The codes that come with newly set up two-factor (replacing any stale set)."""
        return None if self._recovery is None else await self._recovery.issue(admin_id)

    async def describe(self, admin: AdminRecord) -> AdminOut:
        return admin_out(admin, await self._policy.required_for_all())

    async def _check_recovery_code(self, admin: AdminRecord, token: str, code: str) -> None:
        """One recovery code attempt at the login step, counted like a TOTP code."""
        # Counted (per admin, then per pending step) before the code is looked up.
        await self._throttle.count_totp_attempt(admin.id)
        await self._sessions.count_attempt(token, SessionManager.LOGIN)
        # Someone still setting up two-factor has no codes; theirs is just wrong.
        if (
            self._recovery is None
            or admin.totp_secret_sealed is None
            or not await self._recovery.use(admin.id, code)
        ):
            raise InvalidCode()
        await self._throttle.clear_totp(admin.id)
        await self._sessions.drop_pending(token, SessionManager.LOGIN)

    async def _check_code(
        self, admin: AdminRecord, token: str, purpose: str, code: str, setup_secret: str | None
    ) -> None:
        """One code attempt, throttled per admin and per pending step.

        An enrolled admin's code is checked against their saved secret. For
        anyone else it is checked against the secret shown at setup, which is
        saved once a code matches.
        """
        await self._throttle.check_totp(admin.id)
        enrolling = admin.totp_secret_sealed is None
        if enrolling:
            if setup_secret is None:
                raise BadRequest("Start two-factor setup first.")
            secret = setup_secret
        else:
            assert admin.totp_secret_sealed is not None
            secret = self._totp.open(admin.id, admin.totp_secret_sealed)
        # Per admin first: a fresh pending login must not reset the guess budget.
        await self._throttle.count_totp_attempt(admin.id)
        await self._sessions.count_attempt(token, purpose)
        if not await self._totp.verify(admin.id, secret, code):
            raise InvalidCode()
        await self._throttle.clear_totp(admin.id)
        if enrolling:
            await self._directory.set_totp_secret(admin.id, self._totp.seal(admin.id, secret))
        await self._sessions.drop_pending(token, purpose)

    async def change_password(
        self, admin: AdminRecord, current: str, new: str, session_token: str
    ) -> None:
        """Change the user's own password; wrong current passwords are throttled per admin."""
        await self._throttle.begin_password_check(admin.id)
        if not self._hasher.verify(admin.password_hash, current):
            raise InvalidCredentials()
        await self._throttle.password_check_passed(admin.id)
        await self._directory.set_password_hash(admin.id, self._hasher.hash(new))
        await self._sessions.revoke_all(admin.id, keep_token=session_token)

    async def _active_admin(self, admin_id: UUID) -> AdminRecord:
        admin = await self._directory.get(admin_id)
        if admin is None or not admin.is_active:
            raise Unauthenticated()
        return admin


class AdminAccountService:
    """Create, change, reset and delete dashboard users.

    Rules on top of the route's `users` access: nobody changes their own role
    or access, only owners touch owners, and nobody hands out more access than
    they have. The directory itself refuses to lose the last active owner.
    Any change to someone's access ends their sessions. Whether someone must
    use two-factor follows the same rules as their access.
    """

    def __init__(
        self,
        directory: AdminDirectory,
        hasher: PasswordHasher,
        sessions: SessionManager,
        policy: TotpPolicy,
        recovery: RecoveryCodes | None = None,
    ) -> None:
        self._directory = directory
        self._hasher = hasher
        self._sessions = sessions
        self._policy = policy
        self._recovery = recovery

    async def list(self) -> list[AdminOut]:
        everyone = await self._policy.required_for_all()
        return [admin_out(a, everyone) for a in await self._directory.list()]

    async def create(self, actor: AdminRecord, body: AdminCreate) -> AdminOut:
        email = body.email.strip().lower()
        stored = AccessPolicy.to_store(body.role, body.permissions or {})
        self._check_grant(actor, body.role, stored)
        if await self._directory.find_by_email(email):
            raise Conflict("An admin with this email already exists.")
        record = await self._directory.create(
            email, self._hasher.hash(body.password), body.role, stored, body.totp_required
        )
        return await self._out(record)

    async def update(self, actor: AdminRecord, admin_id: UUID, body: AdminUpdate) -> AdminOut:
        target = await self._get(actor, admin_id)
        ends_sessions = False
        if body.role is not None or body.permissions is not None:
            if actor.id == target.id:
                raise Conflict("You cannot change your own role or access.")
            role = body.role or target.role
            if body.permissions is None:
                # Turning a preset into custom starts from what the user has today.
                access = AccessPolicy.of(target)
            elif role == AdminRole.CUSTOM:
                access = body.permissions
            else:
                raise ValidationFailed(
                    "Permissions can only be set for the custom role.",
                    fields=[{"path": "body.permissions", "message": "only for role custom"}],
                )
            stored = AccessPolicy.to_store(role, access)
            self._check_grant(actor, role, stored)
            await self._directory.set_access(admin_id, role, stored)
            ends_sessions = True
        if body.is_active is False and target.is_active:
            self._check_not_self(actor, target, "deactivate")
            await self._directory.set_active(admin_id, False)
            ends_sessions = True
        elif body.is_active is True and not target.is_active:
            await self._directory.set_active(admin_id, True)
        if body.password is not None:
            await self._directory.set_password_hash(admin_id, self._hasher.hash(body.password))
            ends_sessions = True
        if body.totp_required is not None:
            if actor.id == target.id:
                raise Conflict("You cannot change whether two-factor is required for yourself.")
            await self._directory.set_totp_required(admin_id, body.totp_required)
            # Someone signed in without two-factor must now sign in again and set it up.
            if body.totp_required and target.totp_secret_sealed is None:
                ends_sessions = True
        if ends_sessions:
            await self._sessions.revoke_all(admin_id)
        return await self._out(await self._get(actor, admin_id))

    @staticmethod
    def check_can_require_totp_for_all(actor: AdminRecord) -> None:
        """Whoever turns on "two-factor for everyone" must have it set up already,
        so the switch never sends the person flipping it back to the login page."""
        if actor.totp_secret_sealed is None:
            raise Conflict(
                "Set up two-factor for your own account before requiring it for everyone."
            )

    async def end_sessions_without_totp(self) -> int:
        """Sign out everyone without two-factor, once it is required for every user.

        They set it up at their next sign-in. Returns how many were signed out.
        """
        unenrolled = [a for a in await self._directory.list() if a.totp_secret_sealed is None]
        for admin in unenrolled:
            await self._sessions.revoke_all(admin.id)
        return len(unenrolled)

    async def reset_totp(self, actor: AdminRecord, admin_id: UUID) -> None:
        await self._get(actor, admin_id)
        await self._directory.set_totp_secret(admin_id, None)
        if self._recovery is not None:
            await self._recovery.clear(admin_id)
        await self._sessions.revoke_all(admin_id)

    async def delete(self, actor: AdminRecord, admin_id: UUID) -> None:
        target = await self._get(actor, admin_id)
        self._check_not_self(actor, target, "delete")
        await self._directory.delete(admin_id)
        await self._sessions.revoke_all(admin_id)

    async def _out(self, record: AdminRecord) -> AdminOut:
        return admin_out(record, await self._policy.required_for_all())

    async def _get(self, actor: AdminRecord, admin_id: UUID) -> AdminRecord:
        """The target user, if it exists and the actor may manage them."""
        admin = await self._directory.get(admin_id)
        if admin is None:
            raise NotFound("Admin not found.")
        if not AccessPolicy.reaches(actor, admin.role, admin.permissions):
            raise Forbidden("You cannot manage a user with more access than you.")
        return admin

    @staticmethod
    def _check_grant(actor: AdminRecord, role: AdminRole, stored: dict[str, str]) -> None:
        if not AccessPolicy.reaches(actor, role, stored):
            if role == AdminRole.OWNER:
                raise Forbidden("Only an owner can make someone an owner.")
            raise Forbidden("You cannot give more access than you have.")

    @staticmethod
    def _check_not_self(actor: AdminRecord, target: AdminRecord, verb: str) -> None:
        if actor.id == target.id:
            raise Conflict(f"You cannot {verb} your own account.")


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
            email.strip().lower(),
            self._hasher.hash(password.get_secret_value()),
            AdminRole.OWNER,
            {},
        )
        log.info("created the first admin from the environment")
        return True
