from __future__ import annotations

from datetime import timedelta

import pytest
from scb_core.abuse import GatewayPolicyStore, IdentityResolver, ScoringEvent
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import RequestKind
from scb_core.db.models import RequestRecord, SettingEntry
from scb_core.request_log import RequestLog
from scb_core.testing import BotFactory
from sqlalchemy import select

VISITOR = IdentityResolver(b"z" * 32).resolve(["203.0.113.80"], "ua", "NL")


class TestRequestLog:
    async def test_security_row(self, database: Database, clock: FrozenClock) -> None:
        log = RequestLog(database, clock)
        row_id = await log.security(
            identity=VISITOR,
            bot=None,
            event=ScoringEvent.TAMPERING,
            outcome="reverify",
            score_delta=10,
            details={"reason": "seq", "request_id": "abc"},
        )
        async with database.session() as session:
            row = await session.get(RequestRecord, row_id)
        assert row is not None
        assert row.kind is RequestKind.SECURITY
        assert str(row.ip) == "203.0.113.80"
        assert row.ip_hash == VISITOR.ip_hash
        assert row.country == "NL"
        assert row.event == "tampering"
        assert row.score_delta == 10
        assert row.at == clock.now()
        assert row.message is None

    async def test_unknown_visitor(self, database: Database, clock: FrozenClock) -> None:
        log = RequestLog(database, clock)
        row_id = await log.security(
            identity=None, bot=None, event=None, outcome="bad_request", score_delta=0, details={}
        )
        async with database.session() as session:
            row = await session.get(RequestRecord, row_id)
        assert row is not None and row.ip is None and row.ip_hash == ""

    async def test_chat_row(
        self, database: Database, clock: FrozenClock, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        log = RequestLog(database, clock)
        row_id = await log.chat(
            identity=VISITOR,
            bot=bot,
            session_id="sid",
            message="what does it cost? ‮​",
            reply="It is free.",
            label="answered",
            event=None,
            score_delta=0,
            details={"seq": 1},
        )
        async with database.session() as session:
            row = await session.get(RequestRecord, row_id)
        assert row is not None
        assert row.kind is RequestKind.CHAT
        assert row.bot_id == bot.id
        assert row.message == "what does it cost? ‮​"
        assert row.label == "answered"

    async def test_details_are_trimmed_and_sanitised(
        self, database: Database, clock: FrozenClock
    ) -> None:
        log = RequestLog(database, clock)
        row_id = await log.security(
            identity=VISITOR,
            bot=None,
            event=None,
            outcome="x" * 500,
            score_delta=0,
            details={"a": "\x00" + "b" * 1000, "n": 3, "l": list(range(50)), "o": object()},
        )
        async with database.session() as session:
            row = await session.get(RequestRecord, row_id)
        assert row is not None
        assert len(row.details["a"]) == 300 and "\x00" not in row.details["a"]
        assert len(row.details["l"]) == 20
        assert len(row.outcome) == 64

    async def test_write_failure_does_not_raise(self, clock: FrozenClock) -> None:
        broken = Database("postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none")
        try:
            log = RequestLog(broken, clock)
            assert (
                await log.security(
                    identity=VISITOR, bot=None, event=None, outcome="x", score_delta=0, details={}
                )
                is None
            )
        finally:
            await broken.dispose()

    async def test_recent_security_ids(self, database: Database, clock: FrozenClock) -> None:
        log = RequestLog(database, clock)
        old = await log.security(
            identity=VISITOR, bot=None, event=None, outcome="x", score_delta=0, details={}
        )
        clock.advance(timedelta(days=2))
        new = await log.security(
            identity=VISITOR, bot=None, event=None, outcome="x", score_delta=0, details={}
        )
        ids = await log.recent_security_ids(VISITOR.ip_hash, clock.now() - timedelta(days=1))
        assert ids == [new] and old not in ids


class TestPolicyStore:
    async def test_defaults_when_unset(self, database: Database, clock: FrozenClock) -> None:
        policy = await GatewayPolicyStore(database, clock).current()
        assert policy.ban_threshold == 35

    async def test_reads_and_caches(self, database: Database, clock: FrozenClock) -> None:
        store = GatewayPolicyStore(database, clock)
        async with database.session() as session:
            session.add(SettingEntry(key="gateway_policy", value={"warn_threshold": 5}))
            await session.commit()
        assert (await store.current()).warn_threshold == 5
        async with database.session() as session:
            row = await session.get(SettingEntry, "gateway_policy")
            assert row is not None
            row.value = {"warn_threshold": 7}
            await session.commit()
        assert (await store.current()).warn_threshold == 5
        clock.advance(31)
        assert (await store.current()).warn_threshold == 7

    @pytest.mark.parametrize("value", [{"warn_threshold": 99}, "nonsense", [1, 2], None])
    async def test_invalid_stored_policy_falls_back(
        self, database: Database, clock: FrozenClock, value: object
    ) -> None:
        async with database.session() as session:
            session.add(SettingEntry(key="gateway_policy", value=value))
            await session.commit()
        assert (await GatewayPolicyStore(database, clock).current()).warn_threshold == 10

    async def test_rows_land_in_requests_table(self, database: Database) -> None:
        async with database.session() as session:
            assert list(await session.scalars(select(RequestRecord))) == []
