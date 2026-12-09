import pytest
from scb_core.db import Database
from scb_core.db.models import Bot
from scb_core.settings import AppSettings
from sqlalchemy import func, select, text


class TestDatabase:
    @pytest.mark.parametrize(
        "url", ["", "postgresql://scb@db/x", "sqlite:///x.db", "postgresql+psycopg://x"]
    )
    def test_rejects_non_asyncpg_urls(self, url: str) -> None:
        with pytest.raises(ValueError, match="asyncpg"):
            Database(url)

    async def test_session_runs_queries(self, database: Database) -> None:
        async with database.session() as session:
            assert await session.scalar(text("SELECT 41 + 1")) == 42

    async def test_uncommitted_work_is_rolled_back(self, database: Database) -> None:
        async with database.session() as session:
            session.add(Bot(public_id="b_rollback", name="x"))
            await session.flush()
        async with database.session() as session:
            assert await session.scalar(select(func.count()).select_from(Bot)) == 0

    async def test_error_inside_block_discards_changes(self, database: Database) -> None:
        with pytest.raises(RuntimeError):
            async with database.session() as session:
                session.add(Bot(public_id="b_boom", name="x"))
                await session.flush()
                raise RuntimeError("boom")
        async with database.session() as session:
            assert await session.scalar(select(func.count()).select_from(Bot)) == 0

    async def test_objects_stay_readable_after_commit(self, database: Database) -> None:
        async with database.session() as session:
            bot = Bot(public_id="b_after", name="Readable")
            session.add(bot)
            await session.commit()
        assert bot.name == "Readable"

    async def test_fixture_starts_empty(self, database: Database) -> None:
        async with database.session() as session:
            assert await session.scalar(select(func.count()).select_from(Bot)) == 0

    async def test_dispose_then_reuse_reconnects(
        self, database: Database, settings: AppSettings
    ) -> None:
        own = Database(settings.database_url)
        await own.dispose()
        async with own.session() as session:
            assert await session.scalar(text("SELECT 1")) == 1
        await own.dispose()
