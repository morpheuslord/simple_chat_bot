import importlib
import importlib.util

import pytest
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.models import Bot
from scb_core.settings import AppSettings, Environment
from scb_core.testing import BotFactory, DatabaseProvisioner
from sqlalchemy import func, select


class TestSettingsFixture:
    def test_is_a_test_environment(self, settings: AppSettings) -> None:
        assert settings.environment is Environment.TEST
        assert len(settings.master_key) == 32
        assert settings.database_url.startswith("postgresql+asyncpg://")

    def test_clock_is_frozen(self, clock: FrozenClock) -> None:
        assert clock.now() == clock.now()


class TestDatabaseProvisioner:
    @pytest.mark.parametrize(
        "name",
        ['bad"name', "bad name", "x;DROP DATABASE scb", "", "a" * 64, "naïve", "a-b"],
    )
    def test_refuses_unsafe_database_names(self, name: str) -> None:
        with pytest.raises(ValueError):
            DatabaseProvisioner(f"postgresql+asyncpg://scb:scb@localhost:55432/{name}")

    def test_url_keeps_the_password(self, settings: AppSettings) -> None:
        assert ":scb@" in DatabaseProvisioner(settings.database_url).url

    async def test_existing_database_is_left_alone(
        self, database: Database, database_provisioner: DatabaseProvisioner
    ) -> None:
        assert await database_provisioner.ensure_exists() is False

    async def test_empty_removes_rows(
        self, database: Database, database_provisioner: DatabaseProvisioner, bot_factory: BotFactory
    ) -> None:
        await bot_factory()
        await database_provisioner.empty(database)
        async with database.session() as session:
            assert await session.scalar(select(func.count()).select_from(Bot)) == 0


class TestBotFactory:
    async def test_numbers_default_names(self, bot_factory: BotFactory) -> None:
        first, second = await bot_factory(), await bot_factory()
        assert first.name != second.name

    async def test_disabled_bot(self, bot_factory: BotFactory) -> None:
        assert (await bot_factory(enabled=False)).enabled is False


@pytest.mark.skipif(importlib.util.find_spec("pydantic_ai") is None, reason="pydantic_ai absent")
def test_model_requests_are_blocked() -> None:
    models = importlib.import_module("pydantic_ai.models")
    assert models.ALLOW_MODEL_REQUESTS is False
