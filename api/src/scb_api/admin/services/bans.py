"""Ban and exemption changes, done through the gateway's own services."""

from __future__ import annotations

import ipaddress
from datetime import timedelta
from uuid import UUID

from scb_core.abuse import BanNotFound, BanService, ExemptionList, IdentityResolver, ScoreKeeper
from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.db.models import Ban, IpExemption
from sqlalchemy import select

from ..errors import Conflict, NotFound, ValidationFailed
from ..ports import AbuseInspector
from ..schemas.security import BanCreate, ExemptionCreate

# Widest network an admin may ban or exempt in one go.
MAX_WIDTH = {4: 16, 6: 48}


class GatewayBanActions:
    """Routes every admin ban change through BanService and ExemptionList.

    Those services own the Redis copies the public gateway reads, so going
    through them keeps a ban or exemption in force on the next request.
    """

    def __init__(
        self,
        database: Database,
        bans: BanService,
        exemptions: ExemptionList,
        scores: ScoreKeeper,
        resolver: IdentityResolver,
        clock: Clock,
        guard: AbuseInspector,
    ) -> None:
        self._db = database
        self._bans = bans
        self._exemptions = exemptions
        self._scores = scores
        self._resolver = resolver
        self._clock = clock
        self._guard = guard

    @staticmethod
    def _network(text: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
        try:
            network = ipaddress.ip_network(text.strip(), strict=False)
        except ValueError:
            raise ValidationFailed(
                "That is not an IP address or network.",
                fields=[{"path": "body.network", "message": "not an IP address or CIDR"}],
            ) from None
        if network.prefixlen < MAX_WIDTH[network.version]:
            raise ValidationFailed(
                "That network is too wide.",
                fields=[{"path": "body.network", "message": "network is too wide"}],
            )
        return network

    async def impose_manual(self, body: BanCreate, admin_id: UUID) -> UUID:
        network = self._network(body.network)
        if (body.scope == "bot") != (body.bot_id is not None):
            raise ValidationFailed(
                "A bot-scoped ban needs a bot, and an install-wide ban must not name one.",
                fields=[{"path": "body.bot_id", "message": "does not match the scope"}],
            )
        ends_at = (
            self._clock.now() + timedelta(hours=body.duration_hours)
            if body.duration_hours
            else None
        )
        ban = await self._bans.impose_manual(
            str(network), body.reason, created_by=admin_id, ends_at=ends_at, bot_id=body.bot_id
        )
        return ban.id

    async def _network_of(self, ban_id: UUID) -> str:
        async with self._db.session() as s:
            row = await s.get(Ban, ban_id)
        if row is None:
            raise NotFound("Ban not found.")
        return str(row.network)

    async def lift(self, ban_id: UUID, *, mistake: bool = False, note: str | None = None) -> None:
        network = await self._network_of(ban_id)
        try:
            ip_hash = await self._bans.lift(ban_id, mistake=mistake, note=note)
        except BanNotFound:
            raise NotFound("Ban not found.") from None
        if mistake:
            # A false positive: forget the score, the signals and the re-verify stamp so the
            # visitor is not throttled or re-banned by the evidence that was wrong.
            await self._guard.forgive(ip_hash or self._resolver.hash_network(network))
            return
        # A lifted visitor starts clean instead of being re-banned by the old score.
        await self._scores.clear(self._resolver.hash_network(network))

    async def confirm_permanent(self, ban_id: UUID, admin_id: UUID) -> None:
        try:
            await self._bans.confirm_permanent(ban_id, admin_id)
        except BanNotFound:
            raise NotFound("Ban not found.") from None

    async def dismiss_flag(self, ban_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(Ban, ban_id, with_for_update=True)
            if row is None:
                raise NotFound("Ban not found.")
            row.flagged_for_permanent = False
            await s.commit()
        await self._bans.rebuild_mirror()

    async def add_exemption(self, body: ExemptionCreate, admin_id: UUID) -> UUID:
        network = self._network(body.network)
        async with self._db.session() as s:
            exists = await s.scalar(select(IpExemption.id).where(IpExemption.network == network))
        if exists is not None:
            raise Conflict("That network is already exempt.")
        normalised = await self._exemptions.add(str(network), body.note, admin_id)
        async with self._db.session() as s:
            found = await s.scalar(
                select(IpExemption.id).where(
                    IpExemption.network == ipaddress.ip_network(normalised)
                )
            )
        assert found is not None
        return found

    async def remove_exemption(self, exemption_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(IpExemption, exemption_id)
        if row is None:
            raise NotFound("Exemption not found.")
        await self._exemptions.remove(str(row.network))
