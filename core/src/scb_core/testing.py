"""Shared pytest fixtures for every Python package in the repo.

Loaded from the root conftest.py. Point the fixtures at your own database
and Redis index with TEST_DATABASE_URL and TEST_REDIS_URL, for example
``TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test_w5``
and ``TEST_REDIS_URL=redis://localhost:56379/5``.
"""

import base64
import hashlib
import importlib
import importlib.util
import json
import math
import os
import re
import tempfile
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from pydantic_ai.embeddings import TestEmbeddingModel
from pydantic_ai.embeddings.result import EmbeddingResult, EmbedInputType
from pydantic_ai.embeddings.settings import EmbeddingSettings
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RequestUsage
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from scb_core.bots import BotConfig, BotRepository, BotView
from scb_core.clock import FrozenClock
from scb_core.crypto import KeyDerivation, SecretBox
from scb_core.db import Base, Database, MigrationRunner
from scb_core.db.enums import ItemState, MediaKind, ProviderKind, SourceKind
from scb_core.db.models import (
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
    Provider,
)
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.llm.factory import ModelFactory
from scb_core.llm.prices import PriceBook
from scb_core.llm.providers import (
    ProviderConfig,
    ProviderCredentials,
    ProviderCredentialSealer,
    ProviderSource,
)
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


class HashEmbeddingModel(TestEmbeddingModel):
    """A stand-in for the local embedding model: bag-of-words vectors.

    Texts that share words get similar vectors, so retrieval and the
    grounding check behave sensibly without downloading a real model. Wrap it
    in the real `KnowledgeEmbedder` (`KnowledgeEmbedder(Embedder(model))`).
    Set `fail` to make every call raise, and read `calls` to count them.
    """

    __test__ = False

    def __init__(self, dimensions: int = 384) -> None:
        super().__init__("hash-embed", provider_name="test", dimensions=dimensions)
        self.calls = 0
        self.fail = False

    async def embed(
        self,
        inputs: str | Sequence[str],
        *,
        input_type: EmbedInputType,
        settings: EmbeddingSettings | None = None,
    ) -> EmbeddingResult:
        self.calls += 1
        if self.fail:
            raise RuntimeError("embedding model down")
        result = await super().embed(inputs, input_type=input_type, settings=settings)
        return replace(result, embeddings=[self.vector(t) for t in result.inputs])

    def vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dimensions
        for word in re.findall(r"\w+", text.lower()):
            if len(word) < 3:
                continue
            slot = int(hashlib.sha256(word.encode()).hexdigest(), 16) % self._dimensions
            vec[slot] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class SingleModelFactory(ModelFactory):
    """The real ModelFactory, except every provider answers with one test model.

    Provider lookup, enable checks, caching, fallbacks and pricing all run
    for real; only the network model is swapped for a Pydantic AI
    `FunctionModel` or `TestModel`, so no real model is ever called.
    """

    def __init__(
        self, providers: ProviderSource, model: Model, prices: PriceBook | None = None
    ) -> None:
        super().__init__(providers, prices)
        self.model = model

    def native_model(
        self, config: ProviderConfig, model_name: str, settings: ModelSettings | None = None
    ) -> Model:
        return self.model


class ScriptedModel:
    """A Pydantic AI `FunctionModel` that answers with fixed output-tool arguments.

    `args` is one answer, a list used in turn, or a function of the call's
    `AgentInfo` (so one model can play both the answer model and the judge).
    It remembers every call; set `error` to make calls raise.
    """

    def __init__(
        self,
        args: dict[str, Any] | list[dict[str, Any]] | Callable[[AgentInfo], dict[str, Any]],
        name: str = "answer-model",
        input_tokens: int = 1000,
        output_tokens: int = 100,
        error: Exception | None = None,
        cost: Decimal | None = Decimal("0.001"),
    ) -> None:
        self.args = args
        self.calls = 0
        self.prompts: list[list[ModelMessage]] = []
        self.instructions: list[str | None] = []
        self.error = error
        self.usage = RequestUsage(input_tokens=input_tokens, output_tokens=output_tokens, cost=cost)
        self.model = FunctionModel(self._respond, model_name=name)

    def _respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.calls += 1
        self.prompts.append(messages)
        self.instructions.append(info.instructions)
        if self.error is not None:
            raise self.error
        if callable(self.args):
            args = self.args(info)
        elif isinstance(self.args, list):
            args = self.args[min(self.calls - 1, len(self.args) - 1)]
        else:
            args = self.args
        # Plain-text agents (no output tool) get the arguments back as text.
        part = (
            ToolCallPart(info.output_tools[0].name, json.dumps(args))
            if info.output_tools
            else TextPart(json.dumps(args))
        )
        return ModelResponse(
            parts=[part],
            usage=self.usage,
            model_name=self.model.model_name,
        )


class RowSeeder:
    """Writes the rows other parts of the platform normally produce.

    Knowledge chunks and images look as the worker leaves them (chunks are
    embedded with the given embedder), and providers are sealed exactly as
    the admin API seals them.
    """

    def __init__(
        self, database: Database, settings: AppSettings, embedder: KnowledgeEmbedder
    ) -> None:
        self._database = database
        self._settings = settings
        self._embedder = embedder
        box = SecretBox.from_key_derivation(KeyDerivation.from_settings(settings))
        self.sealer = ProviderCredentialSealer(box)

    async def provider(
        self,
        kind: ProviderKind = ProviderKind.OPENAI_COMPATIBLE,
        base_url: str | None = "https://llm.example.com/v1",
        enabled: bool = True,
        credentials: ProviderCredentials | None = None,
    ) -> uuid.UUID:
        provider_id = uuid.uuid4()
        sealed = self.sealer.seal(provider_id, credentials or ProviderCredentials())
        async with self._database.session() as session:
            session.add(
                Provider(
                    id=provider_id,
                    name=f"{kind} test",
                    kind=kind,
                    base_url=base_url,
                    credentials=sealed,
                    enabled=enabled,
                )
            )
            await session.commit()
        return provider_id

    async def source(self, bot_id: uuid.UUID) -> uuid.UUID:
        async with self._database.session() as session:
            row = KnowledgeSource(bot_id=bot_id, kind=SourceKind.FILE, origin="upload:test")
            session.add(row)
            await session.commit()
        return row.id

    async def image(
        self,
        bot_id: uuid.UUID,
        *,
        state: ItemState = ItemState.APPROVED,
        caption: str | None = None,
        content: bytes | None = b"\x89PNG fake",
        source_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """A knowledge image; `content=None` leaves its file missing on disk."""
        name = f"{uuid.uuid4().hex}.png"
        if content is not None:
            media_dir = self._settings.media_dir
            media_dir.mkdir(parents=True, exist_ok=True)
            (media_dir / name).write_bytes(content)
        source_id = source_id or await self.source(bot_id)
        async with self._database.session() as session:
            media = Media(
                bot_id=bot_id,
                kind=MediaKind.KNOWLEDGE_IMAGE,
                path=name,
                mime="image/png",
                bytes=len(content or b""),
                sha256=hashlib.sha256(content or b"").hexdigest(),
            )
            session.add(media)
            await session.flush()
            image = KnowledgeImage(
                bot_id=bot_id, source_id=source_id, media_id=media.id, caption=caption, state=state
            )
            session.add(image)
            await session.commit()
        return image.id

    async def chunk(
        self,
        bot_id: uuid.UUID,
        text: str,
        *,
        state: ItemState = ItemState.APPROVED,
        image_ids: Sequence[uuid.UUID] = (),
        source_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        [vector] = await self._embedder.embed_documents([text])
        source_id = source_id or await self.source(bot_id)
        async with self._database.session() as session:
            chunk = KnowledgeChunk(
                bot_id=bot_id,
                source_id=source_id,
                ordinal=0,
                text=text,
                headings=[],
                location={},
                state=state,
                screen_reasons=[],
                embedding=vector,
            )
            session.add(chunk)
            await session.flush()
            session.add_all(ChunkImage(chunk_id=chunk.id, image_id=i) for i in image_ids)
            await session.commit()
        return chunk.id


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
