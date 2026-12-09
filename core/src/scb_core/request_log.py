"""The request log: one ``requests`` row per chat message and per security event."""

from __future__ import annotations

import ipaddress
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from scb_core.db.enums import RequestKind
from scb_core.db.models import RequestRecord

if TYPE_CHECKING:
    from scb_core.abuse.events import ScoringEvent
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.bots import BotView
    from scb_core.clock import Clock
    from scb_core.db import Database

logger = logging.getLogger(__name__)


class RequestLog:
    """Writes request rows. Visitor messages live here and nowhere else.

    Callers pass only safe details; tokens and keys must never be in them.
    A failed write is reported in the app log (without content) and does
    not fail the visitor's request.
    """

    MAX_DETAIL_TEXT = 300

    def __init__(self, database: Database, clock: Clock) -> None:
        self._database = database
        self._clock = clock

    async def security(
        self,
        *,
        identity: ClientIdentity | None,
        bot: BotView | None,
        event: ScoringEvent | None,
        outcome: str,
        score_delta: int,
        details: dict[str, Any],
    ) -> int | None:
        return await self._write(
            RequestKind.SECURITY,
            identity,
            bot,
            event=event,
            outcome=outcome,
            score_delta=score_delta,
            details=details,
        )

    async def chat(
        self,
        *,
        identity: ClientIdentity,
        bot: BotView,
        session_id: str,
        message: str,
        reply: str,
        label: str,
        event: ScoringEvent | None,
        score_delta: int,
        details: dict[str, Any],
    ) -> int | None:
        return await self._write(
            RequestKind.CHAT,
            identity,
            bot,
            event=event,
            outcome="answered",
            score_delta=score_delta,
            details=details,
            session_id=session_id,
            message=message,
            reply=reply,
            label=label,
        )

    async def recent_security_ids(
        self, ip_hash: str, since: datetime, limit: int = 20
    ) -> list[int]:
        """Ids of the latest security rows for a network, newest first (ban evidence)."""
        async with self._database.session() as session:
            rows = await session.scalars(
                select(RequestRecord.id)
                .where(
                    RequestRecord.ip_hash == ip_hash,
                    RequestRecord.kind == RequestKind.SECURITY,
                    RequestRecord.at >= since,
                )
                .order_by(RequestRecord.id.desc())
                .limit(limit)
            )
            return list(rows)

    async def _write(
        self,
        kind: RequestKind,
        identity: ClientIdentity | None,
        bot: BotView | None,
        *,
        event: ScoringEvent | None,
        outcome: str,
        score_delta: int,
        details: dict[str, Any],
        session_id: str | None = None,
        message: str | None = None,
        reply: str | None = None,
        label: str | None = None,
    ) -> int | None:
        row = RequestRecord(
            at=self._clock.now(),
            bot_id=bot.id if bot else None,
            session_id=session_id,
            ip=ipaddress.ip_address(identity.ip) if identity else None,
            ip_hash=identity.ip_hash if identity else "",
            country=identity.country if identity else None,
            kind=kind,
            label=label,
            event=event.value if event else None,
            message=message,
            reply=reply,
            outcome=outcome[:64],
            score_delta=score_delta,
            details=self._clean(details),
        )
        try:
            async with self._database.session() as session:
                session.add(row)
                await session.commit()
        except (SQLAlchemyError, OSError):
            logger.warning("could not write a %s request row", kind.value, exc_info=True)
            return None
        return row.id

    def _clean(self, details: dict[str, Any]) -> dict[str, Any]:
        """Keep details small and JSON-safe."""
        clean: dict[str, Any] = {}
        for key, value in details.items():
            if isinstance(value, str):
                clean[key] = value.replace("\x00", "")[: self.MAX_DETAIL_TEXT]
            elif isinstance(value, (int, float, bool)) or value is None:
                clean[key] = value
            elif isinstance(value, (list, tuple)):
                clean[key] = [str(item)[: self.MAX_DETAIL_TEXT] for item in value][:20]
            else:
                clean[key] = str(value)[: self.MAX_DETAIL_TEXT]
        return clean
