import uuid
from datetime import UTC, datetime
from decimal import Decimal
from ipaddress import ip_address, ip_network

import pytest
from scb_core.db import Database
from scb_core.db.enums import (
    AdminRole,
    BanKind,
    BanScope,
    ItemState,
    MediaKind,
    ProviderKind,
    RequestKind,
    SourceKind,
    SourceStatus,
    TestRunStatus,
    UsageStage,
)
from scb_core.db.models import (
    Admin,
    AdminSession,
    Ban,
    Bot,
    BotTopicSummary,
    ChunkImage,
    IpExemption,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
    ModelPrice,
    Provider,
    RequestRecord,
    SettingEntry,
    SigningKeyRecord,
    StageUsage,
    TestCase,
    TestRun,
    TestRunResult,
    TestSet,
)
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, StatementError

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def a_vector(first: float) -> list[float]:
    return [first] + [0.0] * 383


async def add_bot(database: Database, public_id: str = "b_model_test") -> Bot:
    async with database.session() as session:
        bot = Bot(public_id=public_id, name="Bot", allowed_origins=["https://a.example"])
        session.add(bot)
        await session.commit()
        return bot


async def add_source(database: Database, bot: Bot) -> KnowledgeSource:
    async with database.session() as session:
        source = KnowledgeSource(bot_id=bot.id, kind=SourceKind.URL, origin="https://a.example/")
        session.add(source)
        await session.commit()
        return source


class TestDefaults:
    async def test_bot_gets_uuid_timestamps_and_defaults(self, database: Database) -> None:
        bot = await add_bot(database)
        async with database.session() as session:
            loaded = await session.get_one(Bot, bot.id)
        assert isinstance(loaded.id, uuid.UUID)
        assert loaded.enabled is True
        assert loaded.config == {}
        assert loaded.created_at.tzinfo is not None
        assert loaded.updated_at >= loaded.created_at

    async def test_raw_insert_uses_server_defaults(self, database: Database) -> None:
        async with database.session() as session:
            row = await session.execute(
                text(
                    "INSERT INTO bots (public_id, name) VALUES ('b_raw', 'Raw') "
                    "RETURNING id, enabled, allowed_origins, config"
                )
            )
            bot_id, enabled, origins, config = row.one()
            await session.commit()
        assert isinstance(bot_id, uuid.UUID)
        assert (enabled, origins, config) == (True, [], {})

    async def test_new_admins_get_the_smallest_preset_and_an_empty_map(
        self, database: Database
    ) -> None:
        async with database.session() as session:
            row = await session.execute(
                text(
                    "INSERT INTO admins (email, password_hash) VALUES ('raw@example.com', 'h') "
                    "RETURNING role, permissions"
                )
            )
            role, permissions = row.one()
            await session.commit()
        assert (role, permissions) == ("viewer", {})
        async with database.session() as session:
            admin = Admin(email="orm@example.com", password_hash="h")
            session.add(admin)
            await session.commit()
            await session.refresh(admin)
        assert admin.role is AdminRole.VIEWER and admin.permissions == {}

    async def test_admin_role_and_map_round_trip(self, database: Database) -> None:
        stored = {"bots": "edit", "cost": "view"}
        async with database.session() as session:
            admin = Admin(
                email="c@example.com", password_hash="h", role=AdminRole.CUSTOM, permissions=stored
            )
            session.add(admin)
            await session.commit()
        async with database.session() as session:
            loaded = await session.get_one(Admin, admin.id)
        assert loaded.role is AdminRole.CUSTOM and loaded.permissions == stored

    async def test_updated_at_moves_on_update(self, database: Database) -> None:
        bot = await add_bot(database)
        async with database.session() as session:
            await session.execute(text("SELECT pg_sleep(0.01)"))
            loaded = await session.get_one(Bot, bot.id)
            loaded.name = "Renamed"
            await session.commit()
            await session.refresh(loaded)
        assert loaded.updated_at > bot.updated_at

    async def test_new_chunks_and_images_start_held(self, database: Database) -> None:
        bot = await add_bot(database)
        source = await add_source(database, bot)
        async with database.session() as session:
            media = Media(
                bot_id=bot.id,
                kind=MediaKind.KNOWLEDGE_IMAGE,
                path="a.png",
                mime="image/png",
                bytes=10,
                sha256="0" * 64,
            )
            session.add(media)
            await session.flush()
            chunk = KnowledgeChunk(bot_id=bot.id, source_id=source.id, ordinal=0, text="Hello")
            image = KnowledgeImage(bot_id=bot.id, source_id=source.id, media_id=media.id)
            session.add_all([chunk, image])
            await session.commit()
        assert chunk.state is ItemState.HELD
        assert image.state is ItemState.HELD
        assert source.status is SourceStatus.QUEUED


class TestEveryTableRoundTrips:
    async def test_insert_and_read_one_row_per_table(self, database: Database) -> None:
        bot = await add_bot(database)
        source = await add_source(database, bot)
        async with database.session() as session:
            admin = Admin(email="owner@example.com", password_hash="$argon2id$x")
            session.add(admin)
            await session.flush()
            media = Media(
                bot_id=bot.id,
                kind=MediaKind.LOGO,
                path="logo.png",
                mime="image/png",
                bytes=1,
                sha256="a" * 64,
            )
            session.add(media)
            await session.flush()
            chunk = KnowledgeChunk(
                bot_id=bot.id,
                source_id=source.id,
                ordinal=1,
                text="Our product encrypts data",
                headings=["Security"],
                location={"page": 1},
                state=ItemState.APPROVED,
                embedding=a_vector(1.0),
            )
            image = KnowledgeImage(
                bot_id=bot.id, source_id=source.id, media_id=media.id, caption="Diagram"
            )
            session.add_all([chunk, image])
            await session.flush()
            request = RequestRecord(
                bot_id=bot.id,
                ip=ip_address("203.0.113.9"),
                ip_hash="h",
                kind=RequestKind.CHAT,
                outcome="answered",
                message="hi",
                label="answered",
            )
            test_set = TestSet(bot_id=bot.id, name="Smoke")
            session.add_all([request, test_set])
            await session.flush()
            case = TestCase(test_set_id=test_set.id, question="Q?", expected_label="answered")
            run = TestRun(test_set_id=test_set.id, bot_id=bot.id, started_by=admin.id)
            session.add_all([case, run])
            await session.flush()
            result = TestRunResult(
                test_run_id=run.id, test_case_id=case.id, question="Q?", reply="A", label="answered"
            )
            session.add(result)
            await session.flush()
            session.add_all(
                [
                    AdminSession(
                        admin_id=admin.id,
                        token_hash="t" * 64,
                        expires_at=NOW,
                        ip=ip_address("2001:db8::1"),
                    ),
                    Provider(name="OpenAI", kind=ProviderKind.OPENAI, credentials=b"sealed"),
                    ModelPrice(
                        provider_kind=ProviderKind.OPENAI,
                        model_name="gpt-x",
                        input_per_mtok=Decimal("0.150000"),
                        output_per_mtok=Decimal("0.6"),
                    ),
                    ChunkImage(chunk_id=chunk.id, image_id=image.id),
                    BotTopicSummary(bot_id=bot.id, summary="Product overview"),
                    StageUsage(
                        request_id=request.id,
                        test_run_result_id=result.id,
                        bot_id=bot.id,
                        stage=UsageStage.ANSWER,
                        provider_kind="openai",
                        model_name="gpt-x",
                        input_tokens=10,
                        output_tokens=5,
                        cost_usd=Decimal("0.000123"),
                    ),
                    Ban(
                        network=ip_network("198.51.100.0/24"),
                        scope=BanScope.INSTALL,
                        kind=BanKind.TEMPORARY,
                        reason="score",
                        starts_at=NOW,
                        evidence_request_ids=[request.id],
                    ),
                    IpExemption(network=ip_network("10.0.0.0/8"), note="office"),
                    SettingEntry(key="answer_mode", value="single_pass"),
                    SigningKeyRecord(kid="k1", secret=b"sealed"),
                ]
            )
            await session.commit()

        async with database.session() as session:
            for model in (
                Admin,
                AdminSession,
                Provider,
                ModelPrice,
                Bot,
                Media,
                KnowledgeSource,
                KnowledgeChunk,
                KnowledgeImage,
                ChunkImage,
                BotTopicSummary,
                RequestRecord,
                StageUsage,
                TestSet,
                TestCase,
                TestRun,
                TestRunResult,
                Ban,
                IpExemption,
                SettingEntry,
                SigningKeyRecord,
            ):
                count = await session.scalar(select(func.count()).select_from(model))
                assert count == 1, model.__tablename__
            loaded_request = await session.get_one(RequestRecord, request.id)
            assert loaded_request.ip == ip_address("203.0.113.9")
            assert request.id == 1
            usage = (await session.scalars(select(StageUsage))).one()
            assert usage.cost_usd == Decimal("0.000123")
            ban = (await session.scalars(select(Ban))).one()
            assert ban.network == ip_network("198.51.100.0/24")
            assert ban.evidence_request_ids == [request.id]
            assert (await session.scalars(select(TestRun))).one().status is TestRunStatus.QUEUED


class TestSearchColumns:
    async def test_tsv_is_filled_from_text(self, database: Database) -> None:
        bot = await add_bot(database)
        source = await add_source(database, bot)
        async with database.session() as session:
            session.add(
                KnowledgeChunk(
                    bot_id=bot.id,
                    source_id=source.id,
                    ordinal=0,
                    text="Encryption keeps customers secure",
                )
            )
            await session.commit()
            hits = await session.scalar(
                select(func.count())
                .select_from(KnowledgeChunk)
                .where(KnowledgeChunk.tsv.op("@@")(func.plainto_tsquery("english", "encrypted")))
            )
        assert hits == 1

    async def test_cosine_distance_orders_by_similarity(self, database: Database) -> None:
        bot = await add_bot(database)
        source = await add_source(database, bot)
        async with database.session() as session:
            near = KnowledgeChunk(
                bot_id=bot.id, source_id=source.id, ordinal=0, text="near", embedding=a_vector(1.0)
            )
            far_vector = [0.0, 1.0] + [0.0] * 382
            far = KnowledgeChunk(
                bot_id=bot.id, source_id=source.id, ordinal=1, text="far", embedding=far_vector
            )
            session.add_all([near, far])
            await session.commit()
            order = await session.scalars(
                select(KnowledgeChunk.text).order_by(
                    KnowledgeChunk.embedding.cosine_distance(a_vector(0.9))
                )
            )
        assert list(order) == ["near", "far"]

    async def test_wrong_vector_size_is_rejected(self, database: Database) -> None:
        bot = await add_bot(database)
        source = await add_source(database, bot)
        async with database.session() as session:
            session.add(
                KnowledgeChunk(
                    bot_id=bot.id, source_id=source.id, ordinal=0, text="x", embedding=[1.0, 2.0]
                )
            )
            with pytest.raises((DBAPIError, StatementError)):
                await session.commit()

    async def test_cidr_containment_finds_banned_network(self, database: Database) -> None:
        async with database.session() as session:
            session.add(
                Ban(
                    network=ip_network("2001:db8:1:2::/64"),
                    scope=BanScope.INSTALL,
                    kind=BanKind.MANUAL,
                    reason="manual",
                    starts_at=NOW,
                )
            )
            await session.commit()
            hit = await session.scalar(
                select(func.count())
                .select_from(Ban)
                .where(Ban.network.op(">>=")(text("'2001:db8:1:2::abcd'::inet")))
            )
        assert hit == 1


class TestConstraints:
    async def test_unknown_enum_value_is_rejected_by_the_database(self, database: Database) -> None:
        async with database.session() as session:
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO providers (name, kind, credentials) VALUES ('x', 'bogus', '')"
                    )
                )

    @pytest.mark.parametrize("role", ["superuser", "OWNER", ""])
    async def test_unknown_admin_role_is_rejected_by_the_database(
        self, database: Database, role: str
    ) -> None:
        async with database.session() as session:
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO admins (email, password_hash, role) "
                        "VALUES ('x@example.com', 'h', :role)"
                    ),
                    {"role": role},
                )

    async def test_admin_role_cannot_be_null(self, database: Database) -> None:
        async with database.session() as session:
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO admins (email, password_hash, role) "
                        "VALUES ('x@example.com', 'h', NULL)"
                    )
                )

    async def test_unknown_enum_value_is_rejected_by_the_model(self, database: Database) -> None:
        async with database.session() as session:
            session.add(Provider(name="x", kind="bogus", credentials=b""))
            with pytest.raises(StatementError):
                await session.commit()

    async def test_bot_scoped_ban_needs_a_bot(self, database: Database) -> None:
        async with database.session() as session:
            session.add(
                Ban(
                    network=ip_network("192.0.2.1/32"),
                    scope=BanScope.BOT,
                    kind=BanKind.TEMPORARY,
                    reason="x",
                    starts_at=NOW,
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()

    async def test_install_ban_must_not_name_a_bot(self, database: Database) -> None:
        bot = await add_bot(database)
        async with database.session() as session:
            session.add(
                Ban(
                    network=ip_network("192.0.2.1/32"),
                    scope=BanScope.INSTALL,
                    bot_id=bot.id,
                    kind=BanKind.TEMPORARY,
                    reason="x",
                    starts_at=NOW,
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()

    async def test_cidr_with_host_bits_is_rejected(self, database: Database) -> None:
        async with database.session() as session:
            with pytest.raises(DBAPIError):
                await session.execute(
                    text("INSERT INTO ip_exemptions (network) VALUES ('10.0.0.1/8')")
                )

    async def test_duplicate_public_id_is_rejected(self, database: Database) -> None:
        await add_bot(database, "b_same")
        with pytest.raises(IntegrityError):
            await add_bot(database, "b_same")

    async def test_duplicate_model_price_is_rejected(self, database: Database) -> None:
        async with database.session() as session:
            for _ in range(2):
                session.add(
                    ModelPrice(
                        provider_kind=ProviderKind.GROQ,
                        model_name="m",
                        input_per_mtok=Decimal(1),
                        output_per_mtok=Decimal(1),
                    )
                )
            with pytest.raises(IntegrityError):
                await session.commit()

    async def test_numeric_overflow_is_rejected(self, database: Database) -> None:
        async with database.session() as session:
            session.add(
                ModelPrice(
                    provider_kind=ProviderKind.GROQ,
                    model_name="m",
                    input_per_mtok=Decimal("10000000"),
                    output_per_mtok=Decimal(1),
                )
            )
            with pytest.raises(DBAPIError):
                await session.commit()


class TestCascades:
    async def test_deleting_a_bot_removes_its_knowledge(self, database: Database) -> None:
        bot = await add_bot(database)
        source = await add_source(database, bot)
        async with database.session() as session:
            session.add(KnowledgeChunk(bot_id=bot.id, source_id=source.id, ordinal=0, text="x"))
            await session.commit()
            await session.execute(text("DELETE FROM bots"))
            await session.commit()
            assert await session.scalar(select(func.count()).select_from(KnowledgeChunk)) == 0
            assert await session.scalar(select(func.count()).select_from(KnowledgeSource)) == 0

    async def test_deleting_old_requests_keeps_usage_rows(self, database: Database) -> None:
        bot = await add_bot(database)
        async with database.session() as session:
            request = RequestRecord(
                bot_id=bot.id, ip_hash="h", kind=RequestKind.SECURITY, outcome="blocked"
            )
            session.add(request)
            await session.flush()
            session.add(
                StageUsage(
                    request_id=request.id,
                    bot_id=bot.id,
                    stage=UsageStage.JUDGE,
                    provider_kind="groq",
                    model_name="m",
                )
            )
            await session.commit()
            await session.execute(text("DELETE FROM requests"))
            await session.commit()
            usage = (await session.scalars(select(StageUsage))).one()
            await session.refresh(usage)
        assert usage.request_id is None
