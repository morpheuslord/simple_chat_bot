from collections.abc import AsyncIterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from scb_core.db import Base, Database, MigrationRunner
from scb_core.settings import AppSettings
from scb_core.testing import DatabaseProvisioner
from sqlalchemy import Connection, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

EXPECTED_TABLES = {
    "admins",
    "admin_recovery_codes",
    "admin_sessions",
    "providers",
    "model_prices",
    "bots",
    "media",
    "knowledge_sources",
    "knowledge_chunks",
    "knowledge_images",
    "chunk_images",
    "knowledge_pages",
    "knowledge_page_links",
    "knowledge_entities",
    "knowledge_entity_mentions",
    "knowledge_relations",
    "bot_topic_summaries",
    "requests",
    "stage_usage",
    "test_sets",
    "test_cases",
    "test_runs",
    "test_run_results",
    "bans",
    "ip_exemptions",
    "settings",
    "signing_keys",
}


@pytest.fixture
async def fresh_database(settings: AppSettings) -> AsyncIterator[DatabaseProvisioner]:
    """A brand-new empty database, dropped again afterwards."""
    base = make_url(settings.database_url)
    url = base.set(database=f"{base.database}_fresh").render_as_string(hide_password=False)
    provisioner = DatabaseProvisioner(url)
    await provisioner.drop()
    assert await provisioner.ensure_exists() is True
    yield provisioner
    await provisioner.drop()


async def table_names(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return set(await connection.run_sync(lambda sync: inspect(sync).get_table_names()))
    finally:
        await engine.dispose()


class TestFreshDatabase:
    async def test_upgrade_creates_every_table(self, fresh_database: DatabaseProvisioner) -> None:
        assert await table_names(fresh_database.url) == set()
        await MigrationRunner().upgrade_head(fresh_database.url)
        assert await table_names(fresh_database.url) == EXPECTED_TABLES | {"alembic_version"}

    async def test_upgrade_installs_pgvector(self, fresh_database: DatabaseProvisioner) -> None:
        await MigrationRunner().upgrade_head(fresh_database.url)
        database = Database(fresh_database.url)
        try:
            async with database.session() as session:
                found = await session.scalar(
                    text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
                )
            assert found == 1
        finally:
            await database.dispose()

    async def test_upgrade_twice_is_harmless(self, fresh_database: DatabaseProvisioner) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        await runner.upgrade_head(fresh_database.url)
        assert EXPECTED_TABLES <= await table_names(fresh_database.url)

    async def test_downgrade_removes_everything_and_upgrade_restores_it(
        self, fresh_database: DatabaseProvisioner
    ) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        await runner.downgrade(fresh_database.url)
        assert await table_names(fresh_database.url) == {"alembic_version"}
        await runner.upgrade_head(fresh_database.url)
        assert EXPECTED_TABLES <= await table_names(fresh_database.url)

    async def test_unreachable_database_raises(self) -> None:
        with pytest.raises(OSError):
            await MigrationRunner().upgrade_head("postgresql+asyncpg://scb:scb@127.0.0.1:1/nothing")


class TestAdminRolesMigration:
    """0003 adds roles: admins that already exist become owners."""

    async def test_existing_admins_become_owners_and_new_ones_viewers(
        self, fresh_database: DatabaseProvisioner
    ) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        await runner.downgrade(fresh_database.url, "0002")
        database = Database(fresh_database.url)
        try:
            async with database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO admins (email, password_hash, is_active) VALUES "
                        "('a@example.com', 'h', true), ('b@example.com', 'h', false)"
                    )
                )
                await session.commit()
            await runner.upgrade_head(fresh_database.url)
            async with database.session() as session:
                rows = (
                    await session.execute(
                        text("SELECT email, role, permissions FROM admins ORDER BY email")
                    )
                ).all()
                assert [tuple(r) for r in rows] == [
                    ("a@example.com", "owner", {}),
                    ("b@example.com", "owner", {}),
                ]
                await session.execute(
                    text("INSERT INTO admins (email, password_hash) VALUES ('c@example.com', 'h')")
                )
                role = await session.scalar(
                    text("SELECT role FROM admins WHERE email = 'c@example.com'")
                )
                assert role == "viewer"
                await session.rollback()
        finally:
            await database.dispose()

    async def test_downgrade_drops_the_columns_and_keeps_the_admins(
        self, fresh_database: DatabaseProvisioner
    ) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        database = Database(fresh_database.url)
        try:
            async with database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO admins (email, password_hash, role) "
                        "VALUES ('a@example.com', 'h', 'editor')"
                    )
                )
                await session.commit()
            await runner.downgrade(fresh_database.url, "0002")
            async with database.session() as session:
                columns = set(
                    (
                        await session.execute(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_name = 'admins'"
                            )
                        )
                    ).scalars()
                )
                count = await session.scalar(text("SELECT count(*) FROM admins"))
            assert "role" not in columns and "permissions" not in columns
            assert count == 1
        finally:
            await database.dispose()


class TestOptionalTotpMigration:
    """0004 adds `admins.totp_required`: off for everyone who already exists."""

    async def test_upgrade_defaults_to_false_and_downgrade_keeps_the_admins(
        self, fresh_database: DatabaseProvisioner
    ) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        await runner.downgrade(fresh_database.url, "0003")
        database = Database(fresh_database.url)

        async def columns() -> set[str]:
            async with database.session() as session:
                query = text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'admins'"
                )
                return set((await session.execute(query)).scalars())

        try:
            assert "totp_required" not in await columns()
            async with database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO admins (email, password_hash, totp_secret) VALUES "
                        "('a@example.com', 'h', 'sealed'), ('b@example.com', 'h', NULL)"
                    )
                )
                await session.commit()
            await runner.upgrade_head(fresh_database.url)
            async with database.session() as session:
                rows = (
                    await session.execute(
                        text("SELECT email, totp_required FROM admins ORDER BY email")
                    )
                ).all()
                assert [tuple(r) for r in rows] == [
                    ("a@example.com", False),
                    ("b@example.com", False),
                ]
                await session.execute(
                    text("UPDATE admins SET totp_required = true WHERE email = 'b@example.com'")
                )
                with pytest.raises(IntegrityError):
                    await session.execute(
                        text("UPDATE admins SET totp_required = NULL WHERE email = 'a@example.com'")
                    )
                await session.rollback()
            await runner.downgrade(fresh_database.url, "0003")
            assert "totp_required" not in await columns()
            async with database.session() as session:
                assert await session.scalar(text("SELECT count(*) FROM admins")) == 2
        finally:
            await database.dispose()


class TestKnowledgeGraphMigration:
    """0006 adds the knowledge-graph tables and the pg_trgm extension."""

    GRAPH_TABLES = frozenset(
        {
            "knowledge_pages",
            "knowledge_page_links",
            "knowledge_entities",
            "knowledge_entity_mentions",
            "knowledge_relations",
        }
    )

    async def test_upgrade_adds_tables_trigram_index_and_downgrade_removes_them(
        self, fresh_database: DatabaseProvisioner
    ) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        database = Database(fresh_database.url)
        try:
            async with database.session() as session:
                trgm = await session.scalar(
                    text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
                )
                index = await session.scalar(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE indexname = 'ix_knowledge_entities_norm_name_trgm'"
                    )
                )
                similarity = await session.scalar(text("SELECT similarity('word', 'two words')"))
            assert trgm == 1
            assert "gin (norm_name gin_trgm_ops)" in str(index)
            assert abs(float(similarity) - 0.3636) < 1e-3
            assert self.GRAPH_TABLES <= await table_names(fresh_database.url)
            await runner.downgrade(fresh_database.url, "0005")
            assert not self.GRAPH_TABLES & await table_names(fresh_database.url)
            await runner.upgrade_head(fresh_database.url)
            assert self.GRAPH_TABLES <= await table_names(fresh_database.url)
        finally:
            await database.dispose()

    async def test_graph_rows_go_with_their_source(self, database: Database) -> None:
        async with database.session() as session:
            bot = (
                await session.execute(
                    text(
                        "INSERT INTO bots (public_id, name) VALUES ('graph-cascade', 'b') "
                        "RETURNING id"
                    )
                )
            ).scalar_one()
            source = (
                await session.execute(
                    text(
                        "INSERT INTO knowledge_sources (bot_id, kind, origin) "
                        "VALUES (:bot, 'url', 'https://x.test') RETURNING id"
                    ),
                    {"bot": bot},
                )
            ).scalar_one()
            chunk = (
                await session.execute(
                    text(
                        "INSERT INTO knowledge_chunks (bot_id, source_id, ordinal, text) "
                        "VALUES (:bot, :source, 0, 'hello') RETURNING id"
                    ),
                    {"bot": bot, "source": source},
                )
            ).scalar_one()
            page = (
                await session.execute(
                    text(
                        "INSERT INTO knowledge_pages (bot_id, source_id, url, url_key) "
                        "VALUES (:bot, :source, 'https://x.test/', 'https://x.test/') RETURNING id"
                    ),
                    {"bot": bot, "source": source},
                )
            ).scalar_one()
            await session.execute(
                text(
                    "INSERT INTO knowledge_page_links (bot_id, source_id, page_id, target_key) "
                    "VALUES (:bot, :source, :page, 'https://x.test/a')"
                ),
                {"bot": bot, "source": source, "page": page},
            )
            entities = [
                (
                    await session.execute(
                        text(
                            "INSERT INTO knowledge_entities "
                            "(bot_id, source_id, name, norm_name, type) "
                            "VALUES (:bot, :source, :name, :name, 'term') RETURNING id"
                        ),
                        {"bot": bot, "source": source, "name": name},
                    )
                ).scalar_one()
                for name in ("alpha", "bravo")
            ]
            await session.execute(
                text(
                    "INSERT INTO knowledge_entity_mentions (entity_id, chunk_id, bot_id) "
                    "VALUES (:entity, :chunk, :bot)"
                ),
                {"entity": entities[0], "chunk": chunk, "bot": bot},
            )
            await session.execute(
                text(
                    "INSERT INTO knowledge_relations "
                    "(bot_id, source_id, subject_id, predicate, object_id, chunk_id, method) "
                    "VALUES (:bot, :source, :a, 'related_to', :b, :chunk, 'json_ld')"
                ),
                {"bot": bot, "source": source, "a": entities[0], "b": entities[1], "chunk": chunk},
            )
            with pytest.raises(IntegrityError):
                async with session.begin_nested():
                    await session.execute(
                        text(
                            "INSERT INTO knowledge_relations "
                            "(bot_id, source_id, subject_id, predicate, object_id, method) "
                            "VALUES (:bot, :source, :a, 'x', :b, 'guess')"
                        ),
                        {"bot": bot, "source": source, "a": entities[0], "b": entities[1]},
                    )
            await session.execute(
                text("DELETE FROM knowledge_sources WHERE id = :s"), {"s": source}
            )
            for table in self.GRAPH_TABLES:
                count = await session.scalar(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
                assert count == 0, table
            await session.rollback()


class TestGradedBansMigration:
    """0008 adds `bans.signals`, `bans.false_positive` and `bans.lift_note`."""

    NEW_COLUMNS = frozenset({"signals", "false_positive", "lift_note"})

    async def test_upgrade_fills_defaults_and_downgrade_keeps_the_bans(
        self, fresh_database: DatabaseProvisioner
    ) -> None:
        runner = MigrationRunner()
        await runner.upgrade_head(fresh_database.url)
        await runner.downgrade(fresh_database.url, "0007")
        database = Database(fresh_database.url)

        async def columns() -> set[str]:
            async with database.session() as session:
                query = text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'bans'"
                )
                return set((await session.execute(query)).scalars())

        try:
            assert not self.NEW_COLUMNS & await columns()
            async with database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO bans (network, scope, kind, reason, starts_at, "
                        "flagged_for_permanent) VALUES "
                        "('198.51.100.1/32', 'install', 'temporary', 'x', now(), true)"
                    )
                )
                await session.commit()
            await runner.upgrade_head(fresh_database.url)
            assert self.NEW_COLUMNS <= await columns()
            async with database.session() as session:
                row = (
                    await session.execute(
                        text(
                            "SELECT signals, false_positive, lift_note, flagged_for_permanent "
                            "FROM bans"
                        )
                    )
                ).one()
                assert tuple(row) == ([], False, None, True)
                with pytest.raises(IntegrityError):
                    await session.execute(text("UPDATE bans SET false_positive = NULL"))
                await session.rollback()
            await runner.downgrade(fresh_database.url, "0007")
            assert not self.NEW_COLUMNS & await columns()
            async with database.session() as session:
                assert await session.scalar(text("SELECT count(*) FROM bans")) == 1
        finally:
            await database.dispose()


class TestSchemaMatchesModels:
    async def test_models_and_migration_agree(self, database: Database) -> None:
        def differences(sync: Connection) -> list[object]:
            context = MigrationContext.configure(sync, opts={"compare_type": True})
            return list(compare_metadata(context, Base.metadata))

        async with database.engine.connect() as connection:
            diff = await connection.run_sync(differences)
        assert diff == []

    async def test_vector_and_text_search_indexes_exist(self, database: Database) -> None:
        async with database.session() as session:
            rows = await session.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE tablename = 'knowledge_chunks'"
                )
            )
            indexes = {name: definition for name, definition in rows}
        assert (
            "USING hnsw (embedding vector_cosine_ops)"
            in indexes["ix_knowledge_chunks_embedding_hnsw"]
        )
        assert "USING gin (tsv)" in indexes["ix_knowledge_chunks_tsv_gin"]

    async def test_tsv_is_a_generated_column(self, database: Database) -> None:
        async with database.session() as session:
            generated = await session.scalar(
                text(
                    "SELECT is_generated FROM information_schema.columns "
                    "WHERE table_name = 'knowledge_chunks' AND column_name = 'tsv'"
                )
            )
        assert generated == "ALWAYS"

    async def test_every_table_has_timestamps(self, database: Database) -> None:
        for table in Base.metadata.sorted_tables:
            assert {"created_at", "updated_at"} <= set(table.columns.keys()), table.name
