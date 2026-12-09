# ruff: noqa: S107
"""Fixtures for tests that run the admin app on real Postgres and Redis.

Run with TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test_w7
and TEST_REDIS_URL=redis://localhost:56379/7.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio  # noqa: F401  (keeps the async fixtures honest)
from scb_api.admin import AdminAppFactory
from scb_api.admin.runtime import AdminRuntime, Integrations
from scb_api.admin.schemas.providers import PriceUpsert
from scb_api.admin.security.passwords import PasswordHasher
from scb_api.admin.services.identity import SqlAdminDirectory
from scb_core.bots import BotView
from scb_core.clock import FrozenClock
from scb_core.crypto import KeyDerivation, SecretBox
from scb_core.db import Database
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings
from scb_core.testing import BotFactory

from ..conftest import Harness


@dataclass
class FakeQueue:
    """Remembers which sources were handed to the worker."""

    enqueued: list[UUID] = field(default_factory=list)

    async def enqueue(self, source_id: UUID) -> None:
        self.enqueued.append(source_id)


@dataclass
class FakeExecutor:
    started: list[UUID] = field(default_factory=list)
    cancelled: list[UUID] = field(default_factory=list)

    async def start(self, run_id: UUID) -> None:
        self.started.append(run_id)

    async def cancel(self, run_id: UUID) -> None:
        self.cancelled.append(run_id)


class FixedPrices:
    def prices(self) -> list[PriceUpsert]:
        return [
            PriceUpsert(
                provider_kind="openai", model_name="gpt-x", input_per_mtok="1", output_per_mtok="2"
            ),
            PriceUpsert(
                provider_kind="openai", model_name="gpt-y", input_per_mtok="3", output_per_mtok="4"
            ),
        ]


class RealHarness(Harness):
    """The same HTTP driver as the fake harness, on the real services."""

    def __init__(
        self,
        settings: AppSettings,
        database: Database,
        redis_store: RedisStore,
        clock: FrozenClock,
        media_dir: Path,
    ) -> None:
        self.settings = settings.model_copy(update={"media_dir": media_dir})
        self.database = database
        self.clock = clock  # type: ignore[assignment]
        self.queue = FakeQueue()
        self.executor = FakeExecutor()
        self.integrations = Integrations(
            ingestion_queue=self.queue, test_runner=self.executor, default_prices=FixedPrices()
        )
        self.runtime = AdminRuntime(self.settings, database, redis_store, clock, self.integrations)
        self.services = self.runtime.services()
        self.hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        self.services.password_hasher = self.hasher
        self.config = self.runtime.config()
        self.app = AdminAppFactory(self.config, self.services).build()
        self.directory = SqlAdminDirectory(database)  # type: ignore[assignment]
        self.sealer = SecretBox.from_key_derivation(KeyDerivation.from_settings(self.settings))  # type: ignore[assignment]
        self.client = None
        self.csrf = None
        import pyotp

        self.totp_secret = pyotp.random_base32()

    async def add_admin(
        self,
        email: str = "owner@example.com",
        password: str = "correct horse battery staple",
        *,
        totp: bool = True,
    ) -> Any:  # type: ignore[override]
        rec = await self.directory.create(email, self.hasher.hash(password))
        if totp:
            sealed = self.sealer.seal(
                self.totp_secret.encode(), b"admins.totp:" + str(rec.id).encode()
            )
            await self.directory.set_totp_secret(rec.id, sealed)
        return rec


@pytest.fixture
async def real(
    settings: AppSettings,
    database: Database,
    redis_store: RedisStore,
    clock: FrozenClock,
    tmp_path: Path,
) -> AsyncIterator[RealHarness]:
    h = RealHarness(settings, database, redis_store, clock, tmp_path / "media")
    await h.open()
    yield h
    await h.close()


@pytest.fixture
async def admin(real: RealHarness) -> RealHarness:
    """A signed-in admin on the real stack."""
    await real.add_admin()
    await real.sign_in()
    return real


@pytest.fixture
async def bot(bot_factory: BotFactory) -> BotView:
    return await bot_factory()
