import re
import uuid
from typing import Any

import pytest
from pydantic import ValidationError
from scb_core.bots import (
    BotConfig,
    BotLimits,
    BotNotFound,
    BotRepository,
    BotView,
    InvalidOrigin,
)
from scb_core.db import Database
from scb_core.testing import BotFactory

PUBLIC_ID = re.compile(r"b_[A-Za-z0-9_-]{22}")


@pytest.fixture
def repository(database: Database) -> BotRepository:
    return BotRepository(database)


class TestCreate:
    async def test_create_returns_a_view(self, repository: BotRepository) -> None:
        bot = await repository.create(
            name="  Sales bot  ",
            allowed_origins=["https://WWW.Company.com", "https://*.company.com"],
            config=BotConfig(persona="Helpful"),
        )
        assert isinstance(bot, BotView)
        assert PUBLIC_ID.fullmatch(bot.public_id)
        assert bot.name == "Sales bot"
        assert bot.enabled is True
        assert bot.allowed_origins == ["https://www.company.com", "https://*.company.com"]
        assert bot.config.persona == "Helpful"

    async def test_public_ids_are_unique_and_random(self, repository: BotRepository) -> None:
        ids = {(await repository.create(f"Bot {n}", [], BotConfig())).public_id for n in range(20)}
        assert len(ids) == 20

    async def test_localhost_origins_can_be_stored(self, repository: BotRepository) -> None:
        bot = await repository.create("Dev", ["http://localhost:5173"], BotConfig())
        assert bot.allowed_origins == ["http://localhost:5173"]

    @pytest.mark.parametrize("name", ["", "   ", "x" * 201, "line\nbreak", "nul\x00"])
    async def test_rejects_bad_names(self, repository: BotRepository, name: str) -> None:
        with pytest.raises(ValidationError):
            await repository.create(name, [], BotConfig())

    @pytest.mark.parametrize(
        "origins", [["https://a.example/"], ["*"], ["http://a.example"], ["javascript:x"]]
    )
    async def test_rejects_bad_origins(self, repository: BotRepository, origins: list[str]) -> None:
        with pytest.raises(InvalidOrigin):
            await repository.create("Bot", origins, BotConfig())
        assert await repository.list() == []

    async def test_rejects_too_many_origins(self, repository: BotRepository) -> None:
        origins = [f"https://site{n}.example" for n in range(200)]
        with pytest.raises(InvalidOrigin):
            await repository.create("Bot", origins, BotConfig())


class TestRead:
    async def test_get_and_get_public(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        bot = await bot_factory()
        assert await repository.get(bot.id) == bot
        assert await repository.get_public(bot.public_id) == bot

    async def test_get_public_returns_disabled_bots_too(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        bot = await bot_factory(enabled=False)
        found = await repository.get_public(bot.public_id)
        assert found is not None
        assert found.enabled is False

    @pytest.mark.parametrize(
        "public_id",
        [
            "",
            "b_",
            "b_doesnotexistdoesnotexi",
            "B_" + "a" * 22,
            "b_" + "a" * 21,
            "b_" + "a" * 23,
            "b_" + "a" * 10_000,
            "b_' OR '1'='1' --aaaaa",
            "b_ééééééééééééééééééééééé",
            "b_aaaaaaaaaaaaaaaaaaaaa\n",
            "../../etc/passwd",
        ],
    )
    async def test_get_public_unknown_or_malformed_is_none(
        self, bot_factory: BotFactory, repository: BotRepository, public_id: str
    ) -> None:
        await bot_factory()
        assert await repository.get_public(public_id) is None

    async def test_get_unknown_is_none(self, repository: BotRepository) -> None:
        assert await repository.get(uuid.uuid4()) is None

    async def test_list_in_creation_order(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        first = await bot_factory(name="First")
        second = await bot_factory(name="Second")
        assert [bot.id for bot in await repository.list()] == [first.id, second.id]

    async def test_list_empty(self, repository: BotRepository) -> None:
        assert await repository.list() == []


class TestUpdate:
    async def test_updates_each_field(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        bot = await bot_factory()
        config = BotConfig(limits=BotLimits(messages_per_session=3))
        updated = await repository.update(
            bot.id,
            name="Renamed",
            enabled=False,
            allowed_origins=["https://new.example"],
            config=config,
        )
        assert (updated.name, updated.enabled) == ("Renamed", False)
        assert updated.allowed_origins == ["https://new.example"]
        assert updated.config.limits.messages_per_session == 3
        assert updated.public_id == bot.public_id
        assert await repository.get(bot.id) == updated

    async def test_accepts_config_as_plain_data(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        bot = await bot_factory()
        updated = await repository.update(bot.id, config={"persona": "Calm"})
        assert updated.config.persona == "Calm"

    async def test_no_changes_returns_current(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        bot = await bot_factory()
        assert await repository.update(bot.id) == bot

    async def test_unknown_bot_raises(self, repository: BotRepository) -> None:
        with pytest.raises(BotNotFound):
            await repository.update(uuid.uuid4(), name="x")

    @pytest.mark.parametrize(
        "changes",
        [
            {"public_id": "b_mine"},
            {"id": uuid.uuid4()},
            {"created_at": None},
            {"surprise": 1},
        ],
    )
    async def test_refuses_fields_that_cannot_change(
        self, bot_factory: BotFactory, repository: BotRepository, changes: dict[str, Any]
    ) -> None:
        bot = await bot_factory()
        with pytest.raises(TypeError):
            await repository.update(bot.id, **changes)
        assert await repository.get(bot.id) == bot

    @pytest.mark.parametrize(
        "changes",
        [
            {"name": ""},
            {"enabled": "yes"},
            {"enabled": 1},
            {"config": {"limits": {"max_message_chars": -5}}},
            {"config": "not a config"},
        ],
    )
    async def test_invalid_values_change_nothing(
        self, bot_factory: BotFactory, repository: BotRepository, changes: dict[str, Any]
    ) -> None:
        bot = await bot_factory()
        with pytest.raises(ValidationError):
            await repository.update(bot.id, **changes)
        assert await repository.get(bot.id) == bot

    async def test_invalid_origins_change_nothing(
        self, bot_factory: BotFactory, repository: BotRepository
    ) -> None:
        bot = await bot_factory()
        with pytest.raises(InvalidOrigin):
            await repository.update(bot.id, allowed_origins=["https://*"])
        assert await repository.get(bot.id) == bot


class TestFactory:
    async def test_factory_defaults(self, bot_factory: BotFactory) -> None:
        bot = await bot_factory()
        assert bot.enabled
        assert bot.allowed_origins == ["https://www.example.com"]
        assert bot.config == BotConfig()
