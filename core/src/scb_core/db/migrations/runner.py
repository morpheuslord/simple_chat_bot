"""Runs Alembic migrations from inside an async program."""

from collections.abc import Callable
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine

type MigrationStep = Callable[[Config], None]


class MigrationRunner:
    """Applies the schema migrations shipped inside scb_core."""

    SCRIPT_LOCATION = Path(__file__).resolve().parent

    async def upgrade_head(self, url: str) -> None:
        """Bring the database at ``url`` up to the latest schema."""
        await self._run(url, lambda config: command.upgrade(config, "head"))

    async def downgrade(self, url: str, revision: str = "base") -> None:
        """Roll the schema back to ``revision`` (everything, by default)."""
        await self._run(url, lambda config: command.downgrade(config, revision))

    def config(self, connection: Connection | None = None) -> Config:
        """An Alembic config for our scripts, optionally bound to a live connection."""
        config = Config()
        config.set_main_option("script_location", str(self.SCRIPT_LOCATION))
        config.attributes["connection"] = connection
        return config

    async def _run(self, url: str, step: MigrationStep) -> None:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(lambda sync: step(self.config(sync)))
        finally:
            await engine.dispose()
