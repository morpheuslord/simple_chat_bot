"""Shared pytest fixtures for every Python package in the repo.

Loaded from the root conftest.py. Point the fixtures at your own database
and Redis index with TEST_DATABASE_URL and TEST_REDIS_URL, for example
``TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test_w5``
and ``TEST_REDIS_URL=redis://localhost:56379/5``.
"""

import base64
import importlib
import importlib.util
import os
import re
import tempfile
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from scb_core.bots import BotConfig, BotRepository, BotView
from scb_core.clock import FrozenClock
from scb_core.db import Base, Database, MigrationRunner
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings, Environment

DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://scb:scb@localhost:55432/scb_test"
DEFAULT_TEST_REDIS_URL = "redis://localhost:56379/15"
# A fixed, test-only master key. Never use it anywhere real.
TEST_MASTER_KEY = base64.b64encode(b"scb-test-master-key-32-bytes!!!!").decode()


class DatabaseProvisioner:
    """Creates, migrates, empties and drops a throwaway test database."""

    _SAFE_NAME = re.compile(r"[A-Za-z0-9_]{1,63}")

    def __init__(self, url: str) -> None:
        self._url = make_url(url)
        name = self._url.database or ""
        if not self._SAFE_NAME.fullmatch(name):
            raise ValueError("test database names may only use letters, digits and underscores")
        self._name = name

    @property
    def url(self) -> str:
        return self._url.render_as_string(hide_password=False)

    async def ensure_exists(self) -> bool:
        """Create the database if it is missing. Returns True when it was created."""
        engine = self._maintenance_engine()
        try:
            async with engine.connect() as connection:
                found = await connection.scalar(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": self._name}
                )
                if found:
                    return False
                try:
                    await connection.execute(text(f'CREATE DATABASE "{self._name}"'))
                except ProgrammingError:
                    # Another test process created it at the same moment.
                    return False
                return True
        finally:
            await engine.dispose()

    async def migrate(self) -> None:
        await MigrationRunner().upgrade_head(self.url)

    async def drop(self) -> None:
        engine = self._maintenance_engine()
        try:
            async with engine.connect() as connection:
                await connection.execute(
                    text(f'DROP DATABASE IF EXISTS "{self._name}" WITH (FORCE)')
                )
        finally:
            await engine.dispose()

    async def empty(self, database: Database) -> None:
        """Remove every row from every table and reset id sequences."""
        names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
        async with database.session() as session:
            await session.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
            await session.commit()

    def _maintenance_engine(self) -> AsyncEngine:
        admin_url = self._url.set(database="postgres")
        return create_async_engine(admin_url, isolation_level="AUTOCOMMIT")


class BotFactory:
    """Creates bots for tests with sensible defaults."""

    def __init__(self, repository: BotRepository) -> None:
        self._repository = repository
        self._count = 0

    async def __call__(
        self,
        name: str | None = None,
        allowed_origins: list[str] | None = None,
        config: BotConfig | None = None,
        enabled: bool = True,
    ) -> BotView:
        self._count += 1
        bot = await self._repository.create(
            name=name or f"Test bot {self._count}",
            allowed_origins=allowed_origins or ["https://www.example.com"],
            config=config or BotConfig(),
        )
        if not enabled:
            bot = await self._repository.update(bot.id, enabled=False)
        return bot


def pytest_configure(config: pytest.Config) -> None:
    """Block real model calls in every test run."""
    if importlib.util.find_spec("pydantic_ai") is not None:
        models: Any = importlib.import_module("pydantic_ai.models")
        models.ALLOW_MODEL_REQUESTS = False


@pytest.fixture(scope="session")
def settings() -> AppSettings:
    """Settings for tests, independent of the developer's real environment."""
    return AppSettings(
        environment=Environment.TEST,
        database_url=os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL),
        redis_url=os.environ.get("TEST_REDIS_URL", DEFAULT_TEST_REDIS_URL),
        app_master_key=TEST_MASTER_KEY,
        chat_domain="chat.test.example",
        # Cloudflare's published always-pass Turnstile test keys.
        turnstile_site_key="1x00000000000000000000AA",
        turnstile_secret_key="1x0000000000000000000000000000000AA",  # noqa: S106
        media_dir=os.path.join(tempfile.gettempdir(), "scb-test-media"),
    )


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock()


@pytest.fixture(scope="session")
def database_provisioner(settings: AppSettings) -> DatabaseProvisioner:
    return DatabaseProvisioner(settings.database_url)


@pytest.fixture(scope="session")
async def migrated_database(
    database_provisioner: DatabaseProvisioner,
) -> AsyncIterator[Database]:
    """One migrated database and engine for the whole test session."""
    await database_provisioner.ensure_exists()
    await database_provisioner.migrate()
    database = Database(database_provisioner.url)
    yield database
    await database.dispose()


@pytest.fixture
async def database(
    migrated_database: Database, database_provisioner: DatabaseProvisioner
) -> Database:
    """The test database, emptied before each test."""
    await database_provisioner.empty(migrated_database)
    return migrated_database


@pytest.fixture
async def redis_store(settings: AppSettings) -> AsyncIterator[RedisStore]:
    """A RedisStore on the test Redis index, emptied before each test."""
    store = RedisStore(settings.redis_url)
    await store.client.flushdb()
    yield store
    await store.close()


@pytest.fixture
def bot_factory(database: Database) -> BotFactory:
    """Call ``await bot_factory(...)`` to create a bot in the test database."""
    return BotFactory(BotRepository(database))
