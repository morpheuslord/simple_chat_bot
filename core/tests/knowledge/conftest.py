import uuid
from datetime import datetime
from typing import Any

import pytest
from scb_core.bots import BotView
from scb_core.db import Database
from scb_core.db.enums import SourceKind, SourceStatus
from scb_core.db.models import KnowledgeSource


class SourceFactory:
    """Creates knowledge sources in the test database."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def __call__(
        self,
        bot: BotView,
        kind: SourceKind = SourceKind.URL,
        status: SourceStatus = SourceStatus.READY,
        settings: dict[str, Any] | None = None,
        last_ingested_at: datetime | None = None,
    ) -> uuid.UUID:
        async with self._database.session() as session:
            source = KnowledgeSource(
                bot_id=bot.id,
                kind=kind,
                origin="https://example.com/",
                settings=settings or {},
                status=status,
                last_ingested_at=last_ingested_at,
            )
            session.add(source)
            await session.commit()
            return source.id

    async def status_of(self, source_id: uuid.UUID) -> tuple[SourceStatus, str | None]:
        async with self._database.session() as session:
            source = await session.get(KnowledgeSource, source_id)
            assert source is not None
            return source.status, source.error


@pytest.fixture
def make_source(database: Database) -> SourceFactory:
    return SourceFactory(database)
