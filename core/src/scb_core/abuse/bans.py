"""Bans: durable in Postgres, mirrored in Redis, matched in-process."""

from __future__ import annotations

import ipaddress
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, or_, select, true

from scb_core.abuse.events import BanSignal
from scb_core.db.enums import BanKind, BanScope
from scb_core.db.models import Ban

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from scb_core.abuse.identity import ClientIdentity
    from scb_core.abuse.policy import PolicySource
    from scb_core.bots import BotView
    from scb_core.clock import Clock
    from scb_core.db import Database
    from scb_core.redis_store import RedisStore
    from scb_core.request_log import RequestLog

__all__ = ["ActiveBan", "BanKind", "BanNotFound", "BanScope", "BanService", "load_signals"]

LIFT_NOTE_MAX = 500


def load_signals(raw: Sequence[object]) -> list[BanSignal]:
    """The signals stored on a ban row, skipping any entry that no longer parses."""
    signals: list[BanSignal] = []
    for item in raw:
        try:
            signals.append(BanSignal.model_validate(item))
        except ValidationError:
            continue
    return signals


class BanNotFound(LookupError):
    """No ban with that id."""


class ActiveBan(BaseModel):
    """A ban as the hot path sees it."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    network: str
    kind: BanKind
    scope: BanScope
    bot_id: UUID | None = None
    ends_at: datetime | None = None
    flagged_for_permanent: bool = False

    @property
    def reference(self) -> str:
        """Short code a visitor can quote to an admin, e.g. ``B-1A2B3C4D``."""
        return f"B-{self.id.hex[:8].upper()}"

    def retry_after_s(self, now: datetime) -> int | None:
        """Seconds until the ban ends, or None for open-ended bans."""
        if self.ends_at is None:
            return None
        return max(1, int((self.ends_at - now).total_seconds()))

    def in_force(self, now: datetime) -> bool:
        return self.ends_at is None or now < self.ends_at

    def covers(self, ip: str, bot: BotView | None) -> bool:
        if self.scope is BanScope.BOT and (bot is None or bot.id != self.bot_id):
            return False
        try:
            address = ipaddress.ip_address(ip)
            network = ipaddress.ip_network(self.network, strict=False)
        except ValueError:
            return False
        return address.version == network.version and address in network


class BanService:
    """Imposes, lifts and checks bans.

    Every active ban is mirrored into one Redis hash plus a version counter.
    Each process keeps the parsed list in memory and reloads it whenever the
    version moves, so a new ban or a lift applies on the very next request
    in every process, and CIDR bans are matched without a database query.
    """

    EVIDENCE_WINDOW = timedelta(hours=24)

    def __init__(
        self,
        database: Database,
        store: RedisStore,
        clock: Clock,
        policies: PolicySource,
        request_log: RequestLog,
    ) -> None:
        self._database = database
        self._store = store
        self._clock = clock
        self._policies = policies
        self._log = request_log
        self._bans: list[ActiveBan] = []
        self._version: str | bytes | None = None

    async def check(self, identity: ClientIdentity, bot: BotView | None) -> ActiveBan | None:
        """The ban in force for this visitor (and bot), if any. Longest-lasting wins."""
        await self._refresh()
        now = self._clock.now()
        found = [ban for ban in self._bans if ban.in_force(now) and ban.covers(identity.ip, bot)]
        if not found:
            return None
        return max(found, key=lambda ban: ban.ends_at or datetime.max.replace(tzinfo=now.tzinfo))

    async def impose_temporary(
        self,
        identity: ClientIdentity,
        reason: str,
        bot: BotView | None = None,
        signals: Sequence[BanSignal] = (),
    ) -> ActiveBan:
        """Automatic ban for crossing the threshold; escalates with repeat offences.

        Several requests from one network can cross the threshold at the same
        moment. A per-network transaction lock turns "is it banned already?"
        and the insert into one step, so such a burst gets exactly one ban:
        it is not stacked, does not escalate and is counted once towards the
        permanent flag. Every caller gets that same ban back.
        """
        policy = await self._policies.current()
        now = self._clock.now()
        network = ipaddress.ip_network(identity.network, strict=False)
        scope = BanScope.BOT if bot else BanScope.INSTALL
        window_start = now - timedelta(days=policy.permanent_flag_window_days)
        stored = [signal.model_dump(mode="json") for signal in signals]
        evidence = await self._log.recent_security_ids(identity.ip_hash, now - self.EVIDENCE_WINDOW)
        async with self._database.session() as session:
            await session.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(str(network), 0)))
            )
            # One automatic ban per network at a time: a request with no bot
            # (e.g. a challenge) must not stack an escalated install-wide ban on
            # top of a bot ban that is already in force, and a bot request is
            # already covered by an install-wide ban.
            same_scope = or_(Ban.scope == BanScope.INSTALL, Ban.bot_id == bot.id) if bot else true()
            existing = await session.scalar(
                select(Ban)
                .where(
                    Ban.network == network,
                    same_scope,
                    Ban.lifted_at.is_(None),
                    or_(Ban.ends_at.is_(None), Ban.ends_at > now),
                )
                .limit(1)
            )
            if existing is not None:
                return self._active(existing)
            prior = await session.scalar(
                select(func.count())
                .select_from(Ban)
                .where(
                    Ban.network == network,
                    Ban.kind == BanKind.TEMPORARY,
                    Ban.starts_at >= window_start,
                    Ban.false_positive.is_(False),
                )
            )
            prior = int(prior or 0)
            row = Ban(
                network=network,
                ip_hash=identity.ip_hash,
                scope=scope,
                bot_id=bot.id if bot else None,
                kind=BanKind.TEMPORARY,
                reason=reason[:500],
                starts_at=now,
                ends_at=now + policy.ban_duration(prior),
                flagged_for_permanent=prior + 1 >= policy.permanent_flag_bans,
                evidence_request_ids=evidence,
                signals=stored,
            )
            return await self._save(session, row)

    async def impose_manual(
        self,
        network: str,
        reason: str,
        created_by: UUID | None = None,
        ends_at: datetime | None = None,
        bot_id: UUID | None = None,
    ) -> ActiveBan:
        """An admin ban on an address or CIDR, open-ended unless ``ends_at`` is given."""
        parsed = ipaddress.ip_network(network.strip(), strict=False)
        now = self._clock.now()
        if ends_at is not None and ends_at <= now:
            raise ValueError("a ban must end in the future")
        row = Ban(
            network=parsed,
            ip_hash=None,
            scope=BanScope.BOT if bot_id else BanScope.INSTALL,
            bot_id=bot_id,
            kind=BanKind.MANUAL,
            reason=reason[:500],
            starts_at=now,
            ends_at=ends_at,
            created_by=created_by,
        )
        async with self._database.session() as session:
            return await self._save(session, row)

    async def lift(
        self, ban_id: UUID, *, mistake: bool = False, note: str | None = None
    ) -> str | None:
        """End a ban now and return its ``ip_hash`` (None for manual bans).

        ``mistake`` marks a false positive: the ban no longer counts towards
        escalation or the permanent flag and its own permanent flag is cleared,
        as is the flag of any later ban of the network that only reached the
        count because of it. A ban already lifted keeps its first lift time,
        so an admin can still mark it a mistake later. ``note`` (cut to 500
        characters) is kept with the lift.
        """
        async with self._database.session() as session:
            row = await session.get(Ban, ban_id, with_for_update=True)
            if row is None:
                raise BanNotFound(str(ban_id))
            if row.lifted_at is None:
                row.lifted_at = self._clock.now()
            if note:
                row.lift_note = note[:LIFT_NOTE_MAX]
            if mistake:
                row.false_positive = True
                row.flagged_for_permanent = False
                await session.flush()
                await self._recount_flags(session, row)
            ip_hash = row.ip_hash
            await session.commit()
        await self.rebuild_mirror()
        return ip_hash

    async def confirm_permanent(self, ban_id: UUID, admin_id: UUID | None = None) -> ActiveBan:
        """Turn a ban flagged for permanence into a permanent one (admin decision)."""
        async with self._database.session() as session:
            row = await session.get(Ban, ban_id, with_for_update=True)
            if row is None or row.lifted_at is not None:
                raise BanNotFound(str(ban_id))
            row.kind = BanKind.PERMANENT
            row.ends_at = None
            row.flagged_for_permanent = False
            if admin_id is not None:
                row.created_by = admin_id
            await session.commit()
            ban = self._active(row)
        await self.rebuild_mirror()
        return ban

    async def rebuild_mirror(self) -> None:
        """Copy every ban in force from Postgres into Redis (startup and after changes)."""
        now = self._clock.now()
        async with self._database.session() as session:
            rows = await session.scalars(
                select(Ban).where(
                    Ban.lifted_at.is_(None), or_(Ban.ends_at.is_(None), Ban.ends_at > now)
                )
            )
            bans = [self._active(row) for row in rows]
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.delete(self._key())
            if bans:
                pipe.hset(self._key(), mapping={str(b.id): b.model_dump_json() for b in bans})
            pipe.incr(self._version_key())
            await pipe.execute()

    async def _recount_flags(self, session: AsyncSession, mistaken: Ban) -> None:
        """Clear permanent flags that counted a ban now known to be a mistake.

        A temporary ban is flagged when it and the network's other temporary
        bans in the window before it reach ``permanent_flag_bans``. Each later
        flagged ban of the network is counted again without the false positives.
        """
        if mistaken.kind is not BanKind.TEMPORARY:
            return
        policy = await self._policies.current()
        window = timedelta(days=policy.permanent_flag_window_days)
        flagged = await session.scalars(
            select(Ban).where(
                Ban.network == mistaken.network,
                Ban.flagged_for_permanent.is_(True),
                Ban.starts_at >= mistaken.starts_at,
                Ban.starts_at <= mistaken.starts_at + window,
            )
        )
        for ban in list(flagged):
            counted = await session.scalar(
                select(func.count())
                .select_from(Ban)
                .where(
                    Ban.network == ban.network,
                    Ban.kind == BanKind.TEMPORARY,
                    Ban.false_positive.is_(False),
                    Ban.starts_at >= ban.starts_at - window,
                    Ban.starts_at <= ban.starts_at,
                )
            )
            if int(counted or 0) < policy.permanent_flag_bans:
                ban.flagged_for_permanent = False

    async def _save(self, session: AsyncSession, row: Ban) -> ActiveBan:
        """Commit a new ban in the caller's transaction, then mirror it to Redis."""
        session.add(row)
        await session.commit()
        ban = self._active(row)
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.hset(self._key(), str(ban.id), ban.model_dump_json())
            pipe.incr(self._version_key())
            await pipe.execute()
        return ban

    async def _refresh(self) -> None:
        version = await self._store.client.get(self._version_key())
        if version == self._version and self._version is not None:
            return
        raw = await self._store.client.hgetall(self._key())
        bans: list[ActiveBan] = []
        for value in raw.values():
            try:
                bans.append(ActiveBan.model_validate_json(value))
            except ValidationError:
                continue
        self._bans = bans
        self._version = version

    @staticmethod
    def _active(row: Ban) -> ActiveBan:
        return ActiveBan(
            id=row.id,
            network=str(row.network),
            kind=row.kind,
            scope=row.scope,
            bot_id=row.bot_id,
            ends_at=row.ends_at,
            flagged_for_permanent=row.flagged_for_permanent,
        )

    def _key(self) -> str:
        return self._store.key("bans")

    def _version_key(self) -> str:
        return self._store.key("bans", "version")
