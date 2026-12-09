"""Daily spend per bot, and for test runs, against their caps."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import ClassVar

from sqlalchemy import func, select

from scb_core.bots import BotView
from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.db.models import SettingEntry, StageUsage
from scb_core.redis_store import RedisStore


class DailySpendLedger:
    """Keeps today's spend in Redis, rebuilt from `stage_usage` when missing.

    Visitor spend lives at `spend:{bot_id}:{yyyymmdd}` and is checked against
    the bot's `daily_spend_cap_usd`. Playground spend lives at
    `spend:test:{yyyymmdd}` across all bots, checked against the
    `test_spend_cap_usd` setting, and never counts toward a bot's cap. Amounts
    are whole micro-dollars (rounded up), so Redis never sees floats. Days
    are UTC.
    """

    MICRO: ClassVar[Decimal] = Decimal(1_000_000)
    TEST_CAP_SETTING: ClassVar[str] = "test_spend_cap_usd"
    # Used until an admin saves a test cap; the dashboard shows the same value.
    DEFAULT_TEST_CAP_USD: ClassVar[Decimal] = Decimal("1.00")
    KEY_TTL: ClassVar[timedelta] = timedelta(days=2)

    def __init__(
        self,
        redis: RedisStore,
        database: Database,
        clock: Clock,
        default_test_cap_usd: Decimal = DEFAULT_TEST_CAP_USD,
    ) -> None:
        self._redis = redis
        self._database = database
        self._clock = clock
        self._default_test_cap = default_test_cap_usd

    async def over_cap(self, bot: BotView, is_test: bool) -> bool:
        cap = await self.test_cap() if is_test else bot.config.limits.daily_spend_cap_usd
        return await self.spent_today(bot, is_test) >= cap

    async def add(self, bot: BotView, cost_usd: Decimal, is_test: bool) -> None:
        if not cost_usd.is_finite() or cost_usd <= 0:
            return
        key = await self._ensure(bot, is_test)
        micro = int((cost_usd * self.MICRO).to_integral_value(rounding=ROUND_CEILING))
        await self._redis.client.incrby(key, micro)

    async def spent_today(self, bot: BotView, is_test: bool) -> Decimal:
        key = await self._ensure(bot, is_test)
        raw = await self._redis.client.get(key)
        return Decimal(int(raw or 0)) / self.MICRO

    async def _ensure(self, bot: BotView, is_test: bool) -> str:
        """Return today's key, seeding it from Postgres if Redis lost it."""
        day = self._clock.now().date()
        key = self._redis.key("spend", "test" if is_test else str(bot.id), day.strftime("%Y%m%d"))
        if await self._redis.client.exists(key):
            return key
        start = datetime.combine(day, time.min, tzinfo=self._clock.now().tzinfo)
        query = select(func.coalesce(func.sum(StageUsage.cost_usd), 0)).where(
            StageUsage.created_at >= start,
            StageUsage.created_at < start + timedelta(days=1),
            StageUsage.is_test.is_(is_test),
        )
        if not is_test:
            query = query.where(StageUsage.bot_id == bot.id)
        async with self._database.session() as session:
            total = Decimal(await session.scalar(query) or 0)
        micro = int((total * self.MICRO).to_integral_value(rounding=ROUND_CEILING))
        # NX: if another process seeded it first, keep theirs.
        await self._redis.client.set(key, micro, ex=int(self.KEY_TTL.total_seconds()), nx=True)
        return key

    async def test_cap(self) -> Decimal:
        """Today's cap on test spend (all bots together)."""
        async with self._database.session() as session:
            value = await session.scalar(
                select(SettingEntry.value).where(SettingEntry.key == self.TEST_CAP_SETTING)
            )
        try:
            cap = Decimal(str(value)) if value is not None else self._default_test_cap
        except ArithmeticError:
            return self._default_test_cap
        return cap if cap.is_finite() and cap >= 0 else self._default_test_cap
