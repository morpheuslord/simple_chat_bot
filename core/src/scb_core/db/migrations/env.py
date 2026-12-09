"""Alembic environment.

Uses a connection handed over by MigrationRunner when there is one, and
otherwise connects to DATABASE_URL (for running the alembic CLI by hand).
"""

import asyncio
import os

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from scb_core.db.models import Base


class AlembicEnvironment:
    """Runs migrations online (live connection) or offline (SQL script)."""

    def __init__(self) -> None:
        self._config = context.config

    def run(self) -> None:
        if context.is_offline_mode():
            self._run_offline()
            return
        connection = self._config.attributes.get("connection")
        if connection is None:
            asyncio.run(self._run_with_own_engine())
        else:
            self._run_with(connection)

    def _url(self) -> str:
        return self._config.get_main_option("sqlalchemy.url") or os.environ["DATABASE_URL"]

    def _run_offline(self) -> None:
        context.configure(
            url=self._url(),
            target_metadata=Base.metadata,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
        )
        with context.begin_transaction():
            context.run_migrations()

    def _run_with(self, connection: Connection) -> None:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()

    async def _run_with_own_engine(self) -> None:
        engine = create_async_engine(self._url())
        try:
            async with engine.begin() as connection:
                await connection.run_sync(self._run_with)
        finally:
            await engine.dispose()


AlembicEnvironment().run()
