"""DailySpendLedger against real Postgres and Redis."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from scb_core.bots import BotConfig, BotLimits
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import UsageStage
from scb_core.db.models import SettingEntry, StageUsage
from scb_core.pipeline.spend import DailySpendLedger
from scb_core.redis_store import RedisStore
from scb_core.testing import BotFactory

NOON = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _cap(usd: str) -> BotConfig:
    return BotConfig(limits=BotLimits(daily_spend_cap_usd=Decimal(usd)))


@pytest.fixture
def ledger(redis_store: RedisStore, database: Database) -> DailySpendLedger:
    return DailySpendLedger(redis_store, database, FrozenClock(NOON))


async def _usage(database: Database, bot_id: object, cost: str, at: datetime, test: bool) -> None:
    async with database.session() as session:
        session.add(
            StageUsage(
                bot_id=bot_id,
                stage=UsageStage.ANSWER,
                provider_kind="openai",
                model_name="m",
                cost_usd=Decimal(cost),
                is_test=test,
                created_at=at,
            )
        )
        await session.commit()


async def test_spend_accumulates_until_the_cap(
    ledger: DailySpendLedger, bot_factory: BotFactory
) -> None:
    bot = await bot_factory(config=_cap("0.01"))
    assert not await ledger.over_cap(bot, is_test=False)
    await ledger.add(bot, Decimal("0.004"), is_test=False)
    await ledger.add(bot, Decimal("0.005"), is_test=False)
    assert await ledger.spent_today(bot, is_test=False) == Decimal("0.009")
    assert not await ledger.over_cap(bot, is_test=False)
    await ledger.add(bot, Decimal("0.001"), is_test=False)
    assert await ledger.over_cap(bot, is_test=False)


async def test_tiny_costs_round_up_to_a_micro_dollar(
    ledger: DailySpendLedger, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    await ledger.add(bot, Decimal("0.0000000001"), is_test=False)
    assert await ledger.spent_today(bot, is_test=False) == Decimal("0.000001")


@pytest.mark.parametrize("cost", [Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("Infinity")])
async def test_nonsense_costs_are_ignored(
    ledger: DailySpendLedger, bot_factory: BotFactory, cost: Decimal
) -> None:
    bot = await bot_factory()
    await ledger.add(bot, cost, is_test=False)
    assert await ledger.spent_today(bot, is_test=False) == 0


async def test_zero_cap_is_always_over(ledger: DailySpendLedger, bot_factory: BotFactory) -> None:
    bot = await bot_factory(config=_cap("0"))
    assert await ledger.over_cap(bot, is_test=False)


async def test_bots_and_test_spend_are_kept_apart(
    ledger: DailySpendLedger, bot_factory: BotFactory
) -> None:
    one = await bot_factory(config=_cap("1"))
    two = await bot_factory(config=_cap("1"))
    await ledger.add(one, Decimal("0.5"), is_test=False)
    await ledger.add(one, Decimal("3"), is_test=True)
    assert await ledger.spent_today(one, is_test=False) == Decimal("0.5")
    assert await ledger.spent_today(two, is_test=False) == 0
    assert await ledger.spent_today(two, is_test=True) == Decimal(3)  # test spend is install-wide
    assert not await ledger.over_cap(one, is_test=False)


async def test_redis_loss_is_rebuilt_from_stage_usage(
    ledger: DailySpendLedger, bot_factory: BotFactory, database: Database
) -> None:
    bot = await bot_factory(config=_cap("1"))
    await _usage(database, bot.id, "0.7", NOON - timedelta(hours=1), test=False)
    await _usage(database, bot.id, "0.4", NOON - timedelta(days=1), test=False)  # yesterday
    await _usage(database, bot.id, "9", NOON, test=True)  # test spend
    assert await ledger.spent_today(bot, is_test=False) == Decimal("0.7")
    await ledger.add(bot, Decimal("0.3"), is_test=False)
    assert await ledger.over_cap(bot, is_test=False)


async def test_new_day_starts_from_zero(
    redis_store: RedisStore, database: Database, bot_factory: BotFactory
) -> None:
    clock = FrozenClock(NOON)
    ledger = DailySpendLedger(redis_store, database, clock)
    bot = await bot_factory(config=_cap("1"))
    await ledger.add(bot, Decimal("1"), is_test=False)
    assert await ledger.over_cap(bot, is_test=False)
    clock.advance(timedelta(hours=12))
    assert not await ledger.over_cap(bot, is_test=False)


async def test_test_cap_comes_from_settings(
    ledger: DailySpendLedger, bot_factory: BotFactory, database: Database
) -> None:
    bot = await bot_factory()
    async with database.session() as session:
        session.add(SettingEntry(key="test_spend_cap_usd", value="0.10"))
        await session.commit()
    await ledger.add(bot, Decimal("0.1"), is_test=True)
    assert await ledger.over_cap(bot, is_test=True)


@pytest.mark.parametrize("value", ["lots", -5, None, {"a": 1}, "NaN"])
async def test_bad_test_cap_setting_uses_default(
    ledger: DailySpendLedger, bot_factory: BotFactory, database: Database, value: object
) -> None:
    bot = await bot_factory()
    async with database.session() as session:
        session.add(SettingEntry(key="test_spend_cap_usd", value=value))
        await session.commit()
    # The default cap is DailySpendLedger.DEFAULT_TEST_CAP_USD ($1.00).
    await ledger.add(bot, Decimal("0.99"), is_test=True)
    assert not await ledger.over_cap(bot, is_test=True)
    await ledger.add(bot, Decimal("0.01"), is_test=True)
    assert await ledger.over_cap(bot, is_test=True)
