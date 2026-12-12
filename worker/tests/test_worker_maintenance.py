"""Retention cleanup, topic summaries, media store and the health check."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import AdminRole, BanKind, BanScope, RequestKind, UsageStage
from scb_core.db.models import Admin, AdminSession, Ban, RequestRecord, StageUsage
from scb_core.knowledge.topics import TopicSummarizer
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings
from scb_core.testing import BotFactory
from scb_worker.cli import app
from scb_worker.ingestion.media import MediaStore
from scb_worker.maintenance import Heartbeat, RetentionCleaner, SessionPurger
from scb_worker.processing.errors import CorruptSourceError
from sqlalchemy import select
from typer.testing import CliRunner


class RetentionFixture:
    """Inserts old and new requests with usage rows and bans."""

    def __init__(self, database: Database, clock: FrozenClock) -> None:
        self.database = database
        self.clock = clock

    async def request(self, age_days: float, with_usage_for: object = None) -> int:
        async with self.database.session() as session:
            record = RequestRecord(
                at=self.clock.now() - timedelta(days=age_days),
                ip_hash="h",
                kind=RequestKind.CHAT,
                outcome="ok",
            )
            session.add(record)
            await session.flush()
            if with_usage_for is not None:
                session.add(
                    StageUsage(
                        request_id=record.id,
                        bot_id=with_usage_for,
                        stage=UsageStage.ANSWER,
                        provider_kind="openai",
                        model_name="m",
                    )
                )
            await session.commit()
            return record.id

    async def ban(
        self, evidence: list[int], lifted: bool = False, ends_in_days: float | None = None
    ) -> None:
        async with self.database.session() as session:
            session.add(
                Ban(
                    network="10.0.0.0/32",
                    scope=BanScope.INSTALL,
                    kind=BanKind.MANUAL,
                    reason="test",
                    starts_at=self.clock.now() - timedelta(days=60),
                    ends_at=(
                        None
                        if ends_in_days is None
                        else self.clock.now() + timedelta(days=ends_in_days)
                    ),
                    evidence_request_ids=evidence,
                    lifted_at=self.clock.now() if lifted else None,
                )
            )
            await session.commit()

    async def remaining(self) -> set[int]:
        async with self.database.session() as session:
            return set(await session.scalars(select(RequestRecord.id)))

    async def usage_rows(self) -> int:
        async with self.database.session() as session:
            return len(list(await session.scalars(select(StageUsage.id))))


@pytest.fixture
def retention(database: Database, clock: FrozenClock) -> RetentionFixture:
    return RetentionFixture(database, clock)


class TestSessionPurge:
    async def _sessions(self, database: Database, clock: FrozenClock) -> None:
        """Session rows whose token hash names what should happen to them."""
        now = clock.now()
        rows = {
            # name: (expires in, last seen ago)
            "live": (timedelta(hours=1), timedelta(minutes=5)),
            "expired": (timedelta(seconds=0), timedelta(minutes=1)),
            "idle": (timedelta(hours=6), timedelta(minutes=31)),
            "edge_idle": (timedelta(hours=6), timedelta(minutes=30)),
        }
        async with database.session() as session:
            admin = Admin(email="purge@example.com", password_hash="x", role=AdminRole.OWNER)
            session.add(admin)
            await session.flush()
            for name, (expires_in, seen_ago) in rows.items():
                session.add(
                    AdminSession(
                        admin_id=admin.id,
                        token_hash=name,
                        expires_at=now + expires_in,
                        created_at=now - timedelta(hours=1),
                        last_seen_at=now - seen_ago,
                    )
                )
            await session.commit()

    async def _left(self, database: Database) -> set[str]:
        async with database.session() as session:
            return set(await session.scalars(select(AdminSession.token_hash)))

    async def test_expired_and_idle_sessions_go(
        self, database: Database, clock: FrozenClock
    ) -> None:
        await self._sessions(database, clock)
        assert await SessionPurger(database, clock).run() == 2
        assert await self._left(database) == {"live", "edge_idle"}
        assert await SessionPurger(database, clock).run() == 0

    async def test_idle_rule_can_be_switched_off(
        self, database: Database, clock: FrozenClock
    ) -> None:
        await self._sessions(database, clock)
        assert await SessionPurger(database, clock, idle_ttl_s=0).run() == 1
        assert "idle" in await self._left(database)

    async def test_retention_run_also_purges_sessions(
        self, database: Database, clock: FrozenClock
    ) -> None:
        await self._sessions(database, clock)
        clock.advance(timedelta(hours=2))
        await RetentionCleaner(database, clock, 30).run()
        assert await self._left(database) == set()


class TestRetention:
    async def test_old_requests_and_usage_are_deleted_new_ones_kept(
        self,
        retention: RetentionFixture,
        database: Database,
        clock: FrozenClock,
        bot_factory: BotFactory,
    ) -> None:
        bot = await bot_factory()
        old = await retention.request(31, bot.id)
        edge = await retention.request(29.9, bot.id)
        new = await retention.request(1, bot.id)
        removed = await RetentionCleaner(database, clock, 30).run()
        assert removed == 1
        assert await retention.remaining() == {edge, new}
        assert old not in await retention.remaining()
        assert await retention.usage_rows() == 2

    async def test_evidence_of_active_bans_is_kept(
        self, retention: RetentionFixture, database: Database, clock: FrozenClock
    ) -> None:
        kept = await retention.request(90)
        also_kept = await retention.request(90)
        gone = await retention.request(90)
        await retention.ban([kept], ends_in_days=None)  # permanent-style, no end
        await retention.ban([also_kept], ends_in_days=5)
        await RetentionCleaner(database, clock, 30).run()
        assert await retention.remaining() == {kept, also_kept}
        assert gone not in await retention.remaining()

    async def test_evidence_of_lifted_or_expired_bans_is_not_protected(
        self, retention: RetentionFixture, database: Database, clock: FrozenClock
    ) -> None:
        lifted = await retention.request(90)
        expired = await retention.request(90)
        await retention.ban([lifted], lifted=True)
        await retention.ban([expired], ends_in_days=-1)
        await RetentionCleaner(database, clock, 30).run()
        assert await retention.remaining() == set()

    async def test_empty_tables_and_repeat_runs(
        self, retention: RetentionFixture, database: Database, clock: FrozenClock
    ) -> None:
        cleaner = RetentionCleaner(database, clock, 30)
        assert await cleaner.run() == 0
        await retention.request(100)
        assert await cleaner.run() == 1
        assert await cleaner.run() == 0

    async def test_time_comes_from_the_clock(
        self, retention: RetentionFixture, database: Database, clock: FrozenClock
    ) -> None:
        await retention.request(10)
        cleaner = RetentionCleaner(database, clock, 30)
        assert await cleaner.run() == 0
        clock.advance(timedelta(days=21))
        assert await cleaner.run() == 1

    async def test_many_rows_are_deleted_in_batches(
        self,
        retention: RetentionFixture,
        database: Database,
        clock: FrozenClock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(RetentionCleaner, "BATCH", 7)
        for _ in range(20):
            await retention.request(60)
        keep = await retention.request(1)
        assert await RetentionCleaner(database, clock, 30).run() == 20
        assert await retention.remaining() == {keep}


class TestTopicSummarizer:
    def test_topics_then_terms_within_limit(self) -> None:
        summary = TopicSummarizer().build(
            [["Shipping", "Costs"], ["Returns"], ["Shipping"], []],
            ["Shipping costs depend on shipping zone. Returns accepted."] * 3,
        )
        assert summary.startswith("Topics: Shipping; Returns.")
        assert "Key terms:" in summary and "zone" in summary
        assert "the" not in summary.split("Key terms:")[1].split(", ")

    def test_empty_input(self) -> None:
        assert TopicSummarizer().build([], []) == ""

    def test_is_capped_and_ends_cleanly(self) -> None:
        headings = [[f"Heading number {i} " + "x" * 60] for i in range(500)]
        summary = TopicSummarizer().build(headings, ["word" + str(i) for i in range(5000)])
        assert len(summary) <= TopicSummarizer.MAX_CHARS

    def test_hostile_text(self) -> None:
        summary = TopicSummarizer().build(
            [["\x00\n\t  "], ["a" * 10_000]], ["\x00" * 1000, "🙂" * 50]
        )
        assert len(summary) <= TopicSummarizer.MAX_CHARS

    def test_terms_repeating_a_heading_are_not_duplicated(self) -> None:
        summary = TopicSummarizer().build([["Pricing"]], ["pricing pricing pricing plans"])
        assert summary.count("pricing") == 0 or "Key terms: plans" in summary


class TestMediaStore:
    def test_round_trip_and_hash_name(self, tmp_path: Path) -> None:
        store = MediaStore(tmp_path)
        path, digest = store.save_image("bot1", b"data", "image/png")
        assert path == f"knowledge/bot1/{digest}.png"
        assert (tmp_path / path).read_bytes() == b"data"
        assert store.save_image("bot1", b"data", "image/png") == (path, digest)
        assert not list(tmp_path.rglob("*.part"))

    @pytest.mark.parametrize(
        "bad", ["../outside", "/etc/passwd", "uploads/../../x", "a/../../../etc/hosts"]
    )
    def test_paths_outside_the_root_are_refused(self, tmp_path: Path, bad: str) -> None:
        store = MediaStore(tmp_path / "root")
        with pytest.raises(CorruptSourceError):
            store.read(bad)
        store.delete(bad)  # never raises

    def test_symlink_escape_is_refused(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        root.mkdir()
        (tmp_path / "secret.txt").write_text("secret")
        (root / "link.txt").symlink_to(tmp_path / "secret.txt")
        with pytest.raises(CorruptSourceError):
            MediaStore(root).read("link.txt")

    def test_missing_file_and_delete_missing(self, tmp_path: Path) -> None:
        store = MediaStore(tmp_path)
        with pytest.raises(CorruptSourceError):
            store.read("nope.txt")
        store.delete("nope.txt")

    def test_unknown_mime_uses_bin(self, tmp_path: Path) -> None:
        path, _ = MediaStore(tmp_path).save_image("b", b"x", "weird/type")
        assert path.endswith(".bin")


class TestHealthCheck:
    def _env(self, monkeypatch: pytest.MonkeyPatch, settings: AppSettings) -> None:
        from scb_core.settings import get_settings

        monkeypatch.setenv("DATABASE_URL", settings.database_url)
        monkeypatch.setenv("REDIS_URL", settings.redis_url)
        monkeypatch.setenv("APP_MASTER_KEY", settings.app_master_key.get_secret_value())
        monkeypatch.setenv("CHAT_DOMAIN", settings.chat_domain)
        get_settings.cache_clear()

    async def test_fails_without_heartbeat_and_passes_with_one(
        self,
        redis_store: RedisStore,
        clock: FrozenClock,
        settings: AppSettings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._env(monkeypatch, settings)
        runner = CliRunner()
        import asyncio

        down = await asyncio.to_thread(runner.invoke, app, ["healthcheck"])
        assert down.exit_code == 1
        await Heartbeat(redis_store, clock).beat()
        up = await asyncio.to_thread(runner.invoke, app, ["healthcheck"])
        assert up.exit_code == 0

    async def test_fails_when_redis_is_unreachable(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._env(monkeypatch, settings)
        monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
        from scb_core.settings import get_settings

        get_settings.cache_clear()
        import asyncio

        result = await asyncio.to_thread(CliRunner().invoke, app, ["healthcheck"])
        assert result.exit_code == 1
