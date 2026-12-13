"""Postgres and Redis backing for admin accounts, sessions and short-lived keys."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from ipaddress import ip_address
from typing import Any
from uuid import UUID, uuid4

from scb_core.abuse import IdentityResolver, InvalidClientAddress
from scb_core.db import Database
from scb_core.db.enums import AdminRole, RequestKind, SessionRoute
from scb_core.db.models import Admin, AdminRecoveryCode, AdminSession, RequestRecord
from scb_core.redis_store import RedisStore
from sqlalchemy import Executable, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from ..errors import Conflict
from ..ports import AdminRecord, SessionRecord


class SqlAdminDirectory:
    """Admin accounts in the `admins` table."""

    NO_OWNER_LEFT = "There must always be at least one active owner."
    _ACTIVE_OWNER = (Admin.role == AdminRole.OWNER) & Admin.is_active.is_(True)

    def __init__(self, database: Database) -> None:
        self._db = database

    @staticmethod
    def _record(row: Admin) -> AdminRecord:
        return AdminRecord(
            id=row.id,
            email=row.email,
            password_hash=row.password_hash,
            totp_secret_sealed=row.totp_secret,
            is_active=row.is_active,
            created_at=row.created_at,
            role=row.role,
            permissions=row.permissions if isinstance(row.permissions, dict) else {},
            totp_required=bool(row.totp_required),
        )

    async def find_by_email(self, email: str) -> AdminRecord | None:
        async with self._db.session() as s:
            row = await s.scalar(select(Admin).where(Admin.email == email))
        return self._record(row) if row else None

    async def get(self, admin_id: UUID) -> AdminRecord | None:
        async with self._db.session() as s:
            row = await s.get(Admin, admin_id)
        return self._record(row) if row else None

    async def list(self) -> list[AdminRecord]:
        async with self._db.session() as s:
            rows = await s.scalars(select(Admin).order_by(Admin.created_at, Admin.id))
            return [self._record(r) for r in rows]

    async def count(self) -> int:
        async with self._db.session() as s:
            return int(await s.scalar(select(func.count()).select_from(Admin)) or 0)

    async def count_active(self) -> int:
        async with self._db.session() as s:
            query = select(func.count()).select_from(Admin).where(Admin.is_active.is_(True))
            return int(await s.scalar(query) or 0)

    async def create(
        self,
        email: str,
        password_hash: str,
        role: AdminRole,
        permissions: Mapping[str, str],
        totp_required: bool = False,
    ) -> AdminRecord:
        # The id is chosen here so a TOTP seed can be sealed against it later.
        row = Admin(
            id=uuid4(),
            email=email,
            password_hash=password_hash,
            role=role,
            permissions=dict(permissions),
            totp_required=totp_required,
        )
        async with self._db.session() as s:
            s.add(row)
            try:
                await s.commit()
            except IntegrityError:
                raise Conflict("An admin with this email already exists.") from None
            await s.refresh(row)
        return self._record(row)

    async def _set(self, admin_id: UUID, **values: Any) -> None:
        await self._change(update(Admin).where(Admin.id == admin_id).values(**values))

    async def _change(self, statement: Executable) -> None:
        """Run one change, refusing it if it would leave no active owner.

        The active owners are locked first, so two people demoting each other
        at the same moment cannot both succeed.
        """
        owners = select(Admin.id).where(self._ACTIVE_OWNER)
        async with self._db.session() as s:
            before = len((await s.scalars(owners.with_for_update())).all())
            await s.execute(statement)
            after = len((await s.scalars(owners)).all())
            if before and not after:
                await s.rollback()
                raise Conflict(self.NO_OWNER_LEFT)
            await s.commit()

    async def set_password_hash(self, admin_id: UUID, password_hash: str) -> None:
        await self._set(admin_id, password_hash=password_hash)

    async def set_totp_secret(self, admin_id: UUID, sealed: bytes | None) -> None:
        """Save a TOTP seed, or remove it. Removing it also removes the recovery codes.

        Both go in one transaction, so a reset two-factor never leaves codes
        behind that would work again once two-factor is set up anew.
        """
        if sealed is not None:
            await self._set(admin_id, totp_secret=sealed)
            return
        async with self._db.session() as s:
            await s.execute(update(Admin).where(Admin.id == admin_id).values(totp_secret=None))
            await s.execute(delete(AdminRecoveryCode).where(AdminRecoveryCode.admin_id == admin_id))
            await s.commit()

    async def set_totp_required(self, admin_id: UUID, required: bool) -> None:
        await self._set(admin_id, totp_required=required)

    async def set_active(self, admin_id: UUID, active: bool) -> None:
        await self._set(admin_id, is_active=active)

    async def set_access(
        self, admin_id: UUID, role: AdminRole, permissions: Mapping[str, str]
    ) -> None:
        await self._set(admin_id, role=role, permissions=dict(permissions))

    async def delete(self, admin_id: UUID) -> None:
        await self._change(delete(Admin).where(Admin.id == admin_id))


class SqlSessionStore:
    """Signed-in sessions in `admin_sessions` (only token hashes are stored)."""

    def __init__(self, database: Database) -> None:
        self._db = database

    @staticmethod
    def _record(row: AdminSession) -> SessionRecord:
        return SessionRecord(
            admin_id=row.admin_id,
            token_hash=row.token_hash,
            expires_at=row.expires_at,
            id=row.id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            ip=str(row.ip) if row.ip is not None else None,
            user_agent=row.user_agent,
            route=str(row.route),
        )

    async def create(
        self,
        admin_id: UUID,
        token_hash: str,
        expires_at: datetime,
        ip: str | None,
        user_agent: str | None,
        route: str = "local",
        now: datetime | None = None,
    ) -> None:
        row = AdminSession(
            admin_id=admin_id,
            token_hash=token_hash,
            expires_at=expires_at,
            ip=ip_address(ip) if ip else None,
            user_agent=user_agent,
            route=SessionRoute(route),
        )
        if now is not None:
            # The app clock, so idle and expiry checks agree with the timestamps.
            row.created_at = now
            row.last_seen_at = now
        async with self._db.session() as s:
            s.add(row)
            await s.commit()

    async def get(self, token_hash: str) -> SessionRecord | None:
        async with self._db.session() as s:
            row = await s.scalar(select(AdminSession).where(AdminSession.token_hash == token_hash))
        return self._record(row) if row else None

    async def touch(self, token_hash: str, at: datetime) -> None:
        query = (
            update(AdminSession)
            .where(AdminSession.token_hash == token_hash, AdminSession.last_seen_at < at)
            .values(last_seen_at=at)
        )
        async with self._db.session() as s:
            await s.execute(query)
            await s.commit()

    async def list_for_admin(self, admin_id: UUID) -> list[SessionRecord]:
        query = (
            select(AdminSession)
            .where(AdminSession.admin_id == admin_id)
            .order_by(AdminSession.last_seen_at.desc(), AdminSession.id)
        )
        async with self._db.session() as s:
            return [self._record(r) for r in await s.scalars(query)]

    async def delete(self, token_hash: str) -> None:
        async with self._db.session() as s:
            await s.execute(delete(AdminSession).where(AdminSession.token_hash == token_hash))
            await s.commit()

    async def delete_by_id(self, admin_id: UUID, session_id: UUID) -> bool:
        query = (
            delete(AdminSession)
            .where(AdminSession.admin_id == admin_id, AdminSession.id == session_id)
            .returning(AdminSession.id)
        )
        async with self._db.session() as s:
            gone = (await s.scalars(query)).all()
            await s.commit()
        return bool(gone)

    async def delete_stale(self, expired_by: datetime, idle_before: datetime | None) -> int:
        stale = AdminSession.expires_at <= expired_by
        if idle_before is not None:
            stale = or_(stale, AdminSession.last_seen_at < idle_before)
        query = delete(AdminSession).where(stale).returning(AdminSession.id)
        async with self._db.session() as s:
            gone = (await s.scalars(query)).all()
            await s.commit()
        return len(gone)

    async def delete_for_admin(self, admin_id: UUID, keep_hash: str | None = None) -> int:
        query = delete(AdminSession).where(AdminSession.admin_id == admin_id)
        if keep_hash:
            query = query.where(AdminSession.token_hash != keep_hash)
        async with self._db.session() as s:
            gone = (await s.scalars(query.returning(AdminSession.id))).all()
            await s.commit()
        return len(gone)


class SqlRecoveryCodeStore:
    """Keyed hashes of unused two-factor recovery codes in `admin_recovery_codes`."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def replace(self, admin_id: UUID, code_hashes: Sequence[str]) -> None:
        async with self._db.session() as s:
            await s.execute(delete(AdminRecoveryCode).where(AdminRecoveryCode.admin_id == admin_id))
            s.add_all(AdminRecoveryCode(admin_id=admin_id, code_hash=h) for h in code_hashes)
            await s.commit()

    async def consume(self, admin_id: UUID, code_hash: str) -> bool:
        # DELETE ... RETURNING: of two requests racing with the same code, one wins.
        query = (
            delete(AdminRecoveryCode)
            .where(AdminRecoveryCode.admin_id == admin_id, AdminRecoveryCode.code_hash == code_hash)
            .returning(AdminRecoveryCode.id)
        )
        async with self._db.session() as s:
            gone = (await s.scalars(query)).all()
            await s.commit()
        return bool(gone)

    async def count(self, admin_id: UUID) -> int:
        query = (
            select(func.count())
            .select_from(AdminRecoveryCode)
            .where(AdminRecoveryCode.admin_id == admin_id)
        )
        async with self._db.session() as s:
            return int(await s.scalar(query) or 0)

    async def clear(self, admin_id: UUID) -> None:
        async with self._db.session() as s:
            await s.execute(delete(AdminRecoveryCode).where(AdminRecoveryCode.admin_id == admin_id))
            await s.commit()


class RedisEphemeralStore:
    """Short-lived keys (pending logins, throttle counters, TOTP replay marks) in Redis."""

    # Lowers a counter without touching its expiry; a missing or zero key is left alone.
    _DECREMENT = """
local v = tonumber(redis.call('GET', KEYS[1]) or '0')
if v > 0 then return redis.call('DECR', KEYS[1]) end
return 0
"""

    def __init__(self, store: RedisStore) -> None:
        self._store = store
        self._decrement = store.client.register_script(self._DECREMENT)

    def _key(self, key: str) -> str:
        return self._store.key(key)

    async def put(self, key: str, value: str, ttl_s: int) -> None:
        await self._store.client.set(self._key(key), value, ex=ttl_s)

    async def get(self, key: str) -> str | None:
        value = await self._store.client.get(self._key(key))
        return None if value is None else str(value)

    async def delete(self, key: str) -> None:
        await self._store.client.delete(self._key(key))

    async def put_if_absent(self, key: str, value: str, ttl_s: int) -> bool:
        return bool(await self._store.client.set(self._key(key), value, ex=ttl_s, nx=True))

    async def increment(self, key: str, ttl_s: int) -> int:
        k = self._key(key)
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.incr(k)
            pipe.expire(k, ttl_s, nx=True)  # only the first increment sets the expiry
            count, _ = await pipe.execute()
        return int(count)

    async def decrement(self, key: str) -> None:
        await self._decrement(keys=[self._key(key)])

    async def ttl(self, key: str) -> int:
        return max(0, int(await self._store.client.ttl(self._key(key))))


class AdminIpHasher:
    """Hashes an address the same way the gateway does, so one address groups across logs."""

    def __init__(self, resolver: IdentityResolver) -> None:
        self._resolver = resolver

    def hash(self, ip: str | None) -> str:
        if ip is None:
            return ""
        try:
            return self._resolver.hash_network(self._resolver.network_of(ip))
        except InvalidClientAddress:
            return ""


class SqlAuditSink:
    """Writes admin audit events as `requests` rows with kind=security."""

    MAX_EVENT = 32  # width of requests.event

    def __init__(self, database: Database, hasher: AdminIpHasher) -> None:
        self._db = database
        self._hasher = hasher

    async def write(
        self,
        *,
        event: str,
        admin_id: UUID | None,
        ip: str | None,
        bot_id: UUID | None,
        details: dict[str, Any],
    ) -> None:
        if len(event) > self.MAX_EVENT:
            raise ValueError(f"audit event name too long: {event}")
        row = RequestRecord(
            bot_id=bot_id,
            ip=ip_address(ip) if ip else None,
            ip_hash=self._hasher.hash(ip),
            kind=RequestKind.SECURITY,
            event=event,
            outcome="ok",
            score_delta=0,
            details={**details, "admin_id": str(admin_id) if admin_id else None},
        )
        async with self._db.session() as s:
            s.add(row)
            await s.commit()
