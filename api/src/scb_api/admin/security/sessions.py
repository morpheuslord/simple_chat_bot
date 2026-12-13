"""Pending logins, sessions and the CSRF token derived from them."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from ..config import AdminConfig
from ..errors import InvalidCode, SessionExpired, Unauthenticated
from ..ports import (
    AdminDirectory,
    AdminRecord,
    Clock,
    EphemeralStore,
    Sealer,
    SessionRecord,
    SessionStore,
)


@dataclass
class PendingLogin:
    admin_id: UUID
    setup_secret: str | None


class SessionManager:
    """Owns the lifecycle of the two cookie tokens. Tokens are stored only as hashes.

    A two-factor step in progress is kept under one of two purposes: LOGIN is
    the step between password and code (keyed by the pending cookie), ENROL is
    a signed-in user setting up or turning off two-factor (keyed by their
    session token). The two never share keys, so neither token works as the other.
    """

    LOGIN = "pending"
    ENROL = "totp-enrol"

    def __init__(
        self,
        config: AdminConfig,
        clock: Clock,
        directory: AdminDirectory,
        sessions: SessionStore,
        ephemeral: EphemeralStore,
        sealer: Sealer,
    ) -> None:
        self._config = config
        self._clock = clock
        self._directory = directory
        self._sessions = sessions
        self._ephemeral = ephemeral
        self._sealer = sealer

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def csrf_for(self, token: str, purpose: str) -> str:
        """The CSRF token bound to a cookie token; cannot be forged without the key."""
        mac = hmac.new(self._config.csrf_key, f"{purpose}:{token}".encode(), hashlib.sha256)
        return base64.urlsafe_b64encode(mac.digest()).decode().rstrip("=")

    # ---- pending (password ok, TOTP not yet; or a signed-in enrolment) ----

    def _pending_key(self, token: str, purpose: str) -> str:
        return f"admin:{purpose}:{self.hash_token(token)}"

    def _attempts_key(self, token: str, purpose: str) -> str:
        return f"admin:{purpose}-attempts:{self.hash_token(token)}"

    async def begin_pending(self, admin_id: UUID, setup_secret: str | None = None) -> str:
        token = secrets.token_urlsafe(32)
        await self.store_pending(token, PendingLogin(admin_id, setup_secret))
        return token

    async def store_pending(self, token: str, pending: PendingLogin, purpose: str = LOGIN) -> None:
        sealed = (
            base64.b64encode(
                self._sealer.seal(pending.setup_secret.encode(), self._context(pending.admin_id))
            ).decode()
            if pending.setup_secret
            else None
        )
        payload = json.dumps({"admin_id": str(pending.admin_id), "setup_secret": sealed})
        await self._ephemeral.put(
            self._pending_key(token, purpose), payload, self._config.pending_ttl_s
        )

    async def load_pending(self, token: str, purpose: str = LOGIN) -> PendingLogin | None:
        raw = await self._ephemeral.get(self._pending_key(token, purpose))
        if raw is None:
            return None
        data = json.loads(raw)
        secret = data["setup_secret"]
        admin_id = UUID(data["admin_id"])
        opened = (
            self._sealer.open(base64.b64decode(secret), self._context(admin_id)).decode()
            if secret
            else None
        )
        return PendingLogin(admin_id, opened)

    @staticmethod
    def _context(admin_id: UUID) -> bytes:
        return b"admins.pending-totp:" + str(admin_id).encode()

    async def count_attempt(self, token: str, purpose: str = LOGIN) -> None:
        """Burn the pending step after too many wrong codes."""
        key = self._attempts_key(token, purpose)
        n = await self._ephemeral.increment(key, self._config.pending_ttl_s)
        if n > self._config.totp_max_attempts:
            await self.drop_pending(token, purpose)
            raise InvalidCode()

    async def drop_pending(self, token: str, purpose: str = LOGIN) -> None:
        await self._ephemeral.delete(self._pending_key(token, purpose))
        await self._ephemeral.delete(self._attempts_key(token, purpose))

    # ---- sessions ----

    # A session's last use is written at most this often, not on every request.
    TOUCH_EVERY = timedelta(seconds=60)

    async def create_session(
        self, admin_id: UUID, ip: str | None, user_agent: str | None, route: str = "local"
    ) -> str:
        token = secrets.token_urlsafe(32)
        now = self._clock.now()
        await self._purge_stale(now)
        expires = now + timedelta(seconds=self._config.session_ttl_s)
        await self._sessions.create(
            admin_id,
            self.hash_token(token),
            expires,
            ip,
            (user_agent or "")[:300] or None,
            route,
            now,
        )
        return token

    async def resolve(self, token: str) -> AdminRecord:
        """The admin behind a session token; ends sessions that are expired or idle.

        Using a session moves its last-seen time forward, but only once a
        minute, so a busy dashboard does not write to the database on every call.
        """
        token_hash = self.hash_token(token)
        record = await self._sessions.get(token_hash)
        if record is None:
            raise Unauthenticated()
        now = self._clock.now()
        if record.expires_at <= now or self._idle(record, now):
            await self._sessions.delete(token_hash)
            raise SessionExpired()
        admin = await self._directory.get(record.admin_id)
        if admin is None or not admin.is_active:
            await self._sessions.delete(token_hash)
            raise Unauthenticated()
        if now - record.last_seen_at >= self.TOUCH_EVERY:
            await self._sessions.touch(token_hash, now)
        return admin

    def _idle(self, record: SessionRecord, now: datetime) -> bool:
        limit = self._config.session_idle_ttl_s
        return limit > 0 and now - record.last_seen_at > timedelta(seconds=limit)

    async def _purge_stale(self, now: datetime) -> int:
        """Delete every expired or idle session (anyone's), so dead rows and the
        addresses and user agents in them do not pile up. Runs at each new sign-in."""
        limit = self._config.session_idle_ttl_s
        idle_before = now - timedelta(seconds=limit) if limit > 0 else None
        return await self._sessions.delete_stale(now, idle_before)

    async def list_sessions(self, admin_id: UUID) -> list[SessionRecord]:
        """The admin's live sessions (expired and idle ones are left out)."""
        now = self._clock.now()
        return [
            r
            for r in await self._sessions.list_for_admin(admin_id)
            if r.expires_at > now and not self._idle(r, now)
        ]

    async def record_for(self, token: str) -> SessionRecord | None:
        """The stored session behind a token, if there is one."""
        return await self._sessions.get(self.hash_token(token))

    async def revoke(self, token: str) -> None:
        await self._sessions.delete(self.hash_token(token))

    async def revoke_by_id(self, admin_id: UUID, session_id: UUID) -> bool:
        """End one of the admin's own sessions; False when it is not theirs or not there."""
        return await self._sessions.delete_by_id(admin_id, session_id)

    async def revoke_all(self, admin_id: UUID, keep_token: str | None = None) -> int:
        keep = self.hash_token(keep_token) if keep_token else None
        return await self._sessions.delete_for_admin(admin_id, keep)
