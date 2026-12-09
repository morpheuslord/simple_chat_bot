"""Loading and saving bots."""

import builtins
import re
import secrets
from typing import Any, ClassVar
from uuid import UUID

from pydantic import StrictBool, TypeAdapter
from sqlalchemy import select

from scb_core.bots.config import BotConfig
from scb_core.bots.origins import OriginPolicy
from scb_core.bots.view import BotName, BotView
from scb_core.db import Database
from scb_core.db.models import Bot


class BotNotFound(LookupError):
    """No bot has the given id."""


class BotRepository:
    """Reads and writes bots and returns them as validated BotView objects."""

    PUBLIC_ID_PATTERN: ClassVar[re.Pattern[str]] = re.compile(r"b_[A-Za-z0-9_-]{22}")
    EDITABLE: ClassVar[dict[str, TypeAdapter[Any]]] = {
        "name": TypeAdapter(BotName),
        "enabled": TypeAdapter(StrictBool),
        "config": TypeAdapter(BotConfig),
    }

    def __init__(self, database: Database) -> None:
        self._database = database

    async def get_public(self, public_id: str) -> BotView | None:
        """Find a bot by its public id, whether enabled or not."""
        if not self.PUBLIC_ID_PATTERN.fullmatch(public_id):
            return None
        async with self._database.session() as session:
            row = await session.scalar(select(Bot).where(Bot.public_id == public_id))
        return self._view(row) if row else None

    async def get(self, bot_id: UUID) -> BotView | None:
        async with self._database.session() as session:
            row = await session.get(Bot, bot_id)
        return self._view(row) if row else None

    async def list(self) -> list[BotView]:
        async with self._database.session() as session:
            rows = await session.scalars(select(Bot).order_by(Bot.created_at, Bot.id))
            return [self._view(row) for row in rows]

    async def create(
        self, name: str, allowed_origins: builtins.list[str], config: BotConfig
    ) -> BotView:
        row = Bot(
            public_id=self._new_public_id(),
            name=self.EDITABLE["name"].validate_python(name),
            enabled=True,
            allowed_origins=self._origins(allowed_origins),
            config=config.model_dump(mode="json"),
        )
        async with self._database.session() as session:
            session.add(row)
            await session.commit()
        return self._view(row)

    async def update(self, bot_id: UUID, **changes: Any) -> BotView:
        """Change any of ``name``, ``enabled``, ``allowed_origins`` or ``config``.

        Everything is validated before anything is written, so a bad value
        leaves the bot untouched.
        """
        values = self._validated(changes)
        async with self._database.session() as session:
            row = await session.get(Bot, bot_id, with_for_update=True)
            if row is None:
                raise BotNotFound(str(bot_id))
            for field, value in values.items():
                setattr(row, field, value)
            await session.commit()
            await session.refresh(row)
        return self._view(row)

    def _validated(self, changes: dict[str, Any]) -> dict[str, Any]:
        unknown = set(changes) - {*self.EDITABLE, "allowed_origins"}
        if unknown:
            raise TypeError(f"bots cannot change these fields: {', '.join(sorted(unknown))}")
        values: dict[str, Any] = {}
        for field, value in changes.items():
            if field == "allowed_origins":
                values[field] = self._origins(value)
            elif field == "config":
                config = self.EDITABLE[field].validate_python(value)
                values[field] = config.model_dump(mode="json")
            else:
                values[field] = self.EDITABLE[field].validate_python(value)
        return values

    @staticmethod
    def _origins(allowed: builtins.list[str]) -> builtins.list[str]:
        # Localhost entries may be stored; whether they count is decided at request time.
        return OriginPolicy(allowed, allow_http_localhost=True).origins

    @staticmethod
    def _new_public_id() -> str:
        return "b_" + secrets.token_urlsafe(16)

    @staticmethod
    def _view(row: Bot) -> BotView:
        return BotView(
            id=row.id,
            public_id=row.public_id,
            name=row.name,
            enabled=row.enabled,
            allowed_origins=list(row.allowed_origins),
            config=BotConfig.model_validate(row.config),
        )
