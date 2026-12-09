"""Networks that are never scored or banned (for example the office)."""

from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from scb_core.db.models import IpExemption

if TYPE_CHECKING:
    from scb_core.db import Database
    from scb_core.redis_store import RedisStore

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class ExemptionList:
    """Exempt networks: stored in ``ip_exemptions``, mirrored in Redis.

    Matching happens in-process. A version counter in Redis tells every
    process when to reload, so changes apply on the next request.
    """

    def __init__(self, database: Database, store: RedisStore) -> None:
        self._database = database
        self._store = store
        self._networks: list[Network] = []
        self._version: str | bytes | None = None

    async def contains(self, ip: str) -> bool:
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return False
        await self._refresh()
        return any(address.version == net.version and address in net for net in self._networks)

    async def add(self, network: str, note: str = "", created_by: UUID | None = None) -> str:
        """Exempt a network (an address or CIDR). Returns it in normalised form."""
        parsed = ipaddress.ip_network(network.strip(), strict=False)
        async with self._database.session() as session:
            await session.execute(
                insert(IpExemption)
                .values(network=parsed, note=note[:500], created_by=created_by)
                .on_conflict_do_update(
                    index_elements=[IpExemption.network], set_={"note": note[:500]}
                )
            )
            await session.commit()
        await self.rebuild_mirror()
        return str(parsed)

    async def remove(self, network: str) -> bool:
        parsed = ipaddress.ip_network(network.strip(), strict=False)
        async with self._database.session() as session:
            result = await session.execute(delete(IpExemption).where(IpExemption.network == parsed))
            await session.commit()
        await self.rebuild_mirror()
        return bool(getattr(result, "rowcount", 0))

    async def rebuild_mirror(self) -> None:
        """Copy every exemption from Postgres into Redis (run at startup and after changes)."""
        async with self._database.session() as session:
            networks = [str(net) for net in await session.scalars(select(IpExemption.network))]
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.delete(self._key())
            if networks:
                pipe.sadd(self._key(), *networks)
            pipe.incr(self._version_key())
            await pipe.execute()

    async def _refresh(self) -> None:
        version = await self._store.client.get(self._version_key())
        if version == self._version and self._version is not None:
            return
        members = await self._store.client.smembers(self._key())
        networks: list[Network] = []
        for member in members:
            try:
                networks.append(ipaddress.ip_network(member, strict=False))
            except ValueError:
                continue
        self._networks = networks
        self._version = version

    def _key(self) -> str:
        return self._store.key("exempt")

    def _version_key(self) -> str:
        return self._store.key("exempt", "version")
