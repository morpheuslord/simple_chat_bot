# ruff: noqa: S107
"""Fixtures for tests that run the admin app on real Postgres and Redis.

Run with TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test_w7
and TEST_REDIS_URL=redis://localhost:56379/7.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, ClassVar
from uuid import UUID

import httpx
import pytest
import pytest_asyncio  # noqa: F401  (keeps the async fixtures honest)
from pydantic_ai import Embedder
from pydantic_ai.models.function import AgentInfo
from scb_api.admin import AdminAppFactory
from scb_api.admin.runtime import AdminRuntime, Integrations
from scb_api.admin.security.passwords import PasswordHasher
from scb_api.admin.services.identity import SqlAdminDirectory
from scb_core.bots import BotView
from scb_core.clock import FrozenClock
from scb_core.crypto import KeyDerivation, SecretBox
from scb_core.db import Database
from scb_core.db.enums import AdminRole
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.jobs import IngestionQueue
from scb_core.llm import PriceCatalog, PriceCatalogFetcher, PriceCatalogStore, ProviderStore
from scb_core.pipeline.assembly import AnswerPipelineAssembly
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings
from scb_core.testing import (
    BotFactory,
    HashEmbeddingModel,
    RowSeeder,
    ScriptedModel,
    SingleModelFactory,
)

from ..conftest import Harness


class RecordingQueue(IngestionQueue):
    """The worker's real queue, remembering which sources were handed to it."""

    def __init__(self, redis_store: RedisStore, database: Database, clock: FrozenClock) -> None:
        super().__init__(redis_store, database, clock)
        self.enqueued: list[UUID] = []

    async def enqueue_source(self, source_id: UUID) -> None:
        await super().enqueue_source(source_id)
        self.enqueued.append(source_id)


class FixedPrices(PriceCatalogStore):
    """A two-model stand-in for the stored genai-prices catalog."""

    RAW: ClassVar[list[dict[str, Any]]] = [
        {
            "id": "openai",
            "name": "OpenAI",
            "api_pattern": "https://api\\.openai\\.com",
            "models": [
                {
                    "id": name,
                    "match": {"equals": name},
                    "prices": {"input_mtok": i, "output_mtok": o},
                }
                for name, i, o in (("gpt-x", 1, 2), ("gpt-y", 3, 4))
            ],
        }
    ]

    async def current(self) -> PriceCatalog:
        return PriceCatalog.from_providers(self.RAW)


class NoNetworkFetcher(PriceCatalogFetcher):
    """Runs "Refresh now" offline: every download fails like on an air-gapped box."""

    def __init__(self) -> None:
        super().__init__(httpx.MockTransport(self._refuse))

    @staticmethod
    def _refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)


class ModelScript:
    """What the one test model answers: the judge always says ok; the answer call
    returns `answer` (a not_in_knowledge reply until a test sets it)."""

    def __init__(self) -> None:
        self.answer: dict[str, Any] = {"label": "not_in_knowledge"}
        self.model = ScriptedModel(self._respond, name="test-model")

    def _respond(self, info: AgentInfo) -> dict[str, Any]:
        if not info.output_tools:  # a plain-text call, like the provider check
            return {"reply": "OK"}
        schema = info.output_tools[0].parameters_json_schema
        return {"verdict": "ok"} if "verdict" in schema.get("properties", {}) else self.answer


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
        # The fixture owns this folder; close() must leave it alone.
        self.media_dir = media_dir
        self.owns_media_dir = False
        self.database = database
        self.clock = clock  # type: ignore[assignment]
        self.embedding_model = HashEmbeddingModel()
        self.seeder = RowSeeder(
            database, self.settings, KnowledgeEmbedder(Embedder(self.embedding_model))
        )
        self.script = ModelScript()
        self.queue = RecordingQueue(redis_store, database, clock)
        self.integrations = Integrations(
            assembly=AnswerPipelineAssembly(
                self.settings,
                database,
                redis_store,
                clock,
                embedder=KnowledgeEmbedder(Embedder(self.embedding_model)),
                factory=SingleModelFactory(
                    ProviderStore(database, self.seeder.sealer), self.script.model.model
                ),
                price_catalogs=FixedPrices(database),
            ),
            ingestion_queue=self.queue,
            price_fetcher=NoNetworkFetcher(),
        )
        self.runtime = AdminRuntime(self.settings, database, redis_store, clock, self.integrations)
        self.services = self.runtime.services()
        assert self.runtime.executor is not None
        self.executor = self.runtime.executor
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

    async def close(self) -> None:
        await self.executor.close()
        await super().close()

    async def add_admin(
        self,
        email: str = "owner@example.com",
        password: str = "correct horse battery staple",
        *,
        totp: bool = True,
        role: AdminRole = AdminRole.OWNER,
        permissions: dict[str, Any] | None = None,
        totp_required: bool = False,
    ) -> Any:
        rec = await self.directory.create(
            email, self.hasher.hash(password), role, permissions or {}, totp_required
        )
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
