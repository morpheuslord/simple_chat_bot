"""ORM models for every table in the platform.

Enum columns are stored as short text with a CHECK constraint, so adding a
value later is a small migration instead of an ALTER TYPE.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CIDR, INET, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from scb_core.db.enums import (
    AdminRole,
    BanKind,
    BanScope,
    ItemState,
    MediaKind,
    PriceSource,
    ProviderKind,
    RelationMethod,
    RequestKind,
    SessionRoute,
    SourceKind,
    SourceStatus,
    TestRunStatus,
    UsageStage,
)

EMBEDDING_DIMENSIONS = 384

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Columns:
    """Column shapes that repeat across tables."""

    @staticmethod
    def choice[E: StrEnum](enum_type: type[E]) -> Enum:
        """A text column limited to the values of a StrEnum."""
        return Enum(
            enum_type,
            name=enum_type.__name__.lower(),
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        )

    @staticmethod
    def text_array() -> Any:
        return mapped_column(ARRAY(Text), server_default=text("'{}'"), default=list)

    @staticmethod
    def json_object() -> Any:
        return mapped_column(JSONB, server_default=text("'{}'::jsonb"), default=dict)

    @staticmethod
    def json_array() -> Any:
        return mapped_column(JSONB, server_default=text("'[]'::jsonb"), default=list)


class Base(DeclarativeBase):
    """Declarative base for every table. All tables carry created_at and updated_at."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        uuid.UUID: UUID(as_uuid=True),
    }

    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=100)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), sort_order=101
    )


class UuidKey:
    """Mixin for tables keyed by a random UUID."""

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
        sort_order=-100,
    )


# Admins ---------------------------------------------------------------------


class Admin(UuidKey, Base):
    __tablename__ = "admins"

    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    totp_secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    # New rows default to the smallest preset; the app always sets the role it means.
    role: Mapped[AdminRole] = mapped_column(
        Columns.choice(AdminRole), server_default=text("'viewer'"), default=AdminRole.VIEWER
    )
    # {area: level}, only read for the `custom` role.
    permissions: Mapped[dict[str, Any]] = Columns.json_object()
    # Must this user set up two-factor? The install-wide switch can require it for everyone.
    totp_required: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=False
    )


class AdminSession(UuidKey, Base):
    __tablename__ = "admin_sessions"

    admin_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("admins.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    # Moved forward (at most once a minute) by each request; idle sessions end.
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    route: Mapped[SessionRoute] = mapped_column(
        Columns.choice(SessionRoute), server_default=text("'local'"), default=SessionRoute.LOCAL
    )


class AdminRecoveryCode(UuidKey, Base):
    """One single-use two-factor recovery code, stored only as a keyed hash."""

    __tablename__ = "admin_recovery_codes"
    # Also the index for looking up an admin's codes.
    __table_args__ = (UniqueConstraint("admin_id", "code_hash"),)

    admin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admins.id", ondelete="CASCADE"))
    code_hash: Mapped[str] = mapped_column(String(64))


# Providers and prices -------------------------------------------------------


class Provider(UuidKey, Base):
    __tablename__ = "providers"

    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[ProviderKind] = mapped_column(Columns.choice(ProviderKind))
    base_url: Mapped[str | None] = mapped_column(Text)
    credentials: Mapped[bytes] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)


class ModelPrice(UuidKey, Base):
    __tablename__ = "model_prices"
    __table_args__ = (UniqueConstraint("provider_kind", "model_name"),)

    provider_kind: Mapped[ProviderKind] = mapped_column(Columns.choice(ProviderKind))
    model_name: Mapped[str] = mapped_column(String(200))
    input_per_mtok: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    output_per_mtok: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    cache_read_per_mtok: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), server_default=text("0"), default=Decimal(0)
    )
    cache_write_per_mtok: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), server_default=text("0"), default=Decimal(0)
    )
    source: Mapped[PriceSource] = mapped_column(
        Columns.choice(PriceSource),
        server_default=PriceSource.DEFAULT.value,
        default=PriceSource.DEFAULT,
    )


# Bots and media -------------------------------------------------------------


class Bot(UuidKey, Base):
    __tablename__ = "bots"

    public_id: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    allowed_origins: Mapped[list[str]] = Columns.text_array()
    config: Mapped[dict[str, Any]] = Columns.json_object()


class Media(UuidKey, Base):
    __tablename__ = "media"

    bot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[MediaKind] = mapped_column(Columns.choice(MediaKind))
    path: Mapped[str] = mapped_column(Text)
    mime: Mapped[str] = mapped_column(String(127))
    bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)


# Knowledge ------------------------------------------------------------------


class KnowledgeSource(UuidKey, Base):
    __tablename__ = "knowledge_sources"

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    kind: Mapped[SourceKind] = mapped_column(Columns.choice(SourceKind))
    origin: Mapped[str] = mapped_column(Text)
    filename: Mapped[str | None] = mapped_column(Text)
    settings: Mapped[dict[str, Any]] = Columns.json_object()
    status: Mapped[SourceStatus] = mapped_column(
        Columns.choice(SourceStatus),
        server_default=SourceStatus.QUEUED.value,
        default=SourceStatus.QUEUED,
    )
    error: Mapped[str | None] = mapped_column(Text)
    last_ingested_at: Mapped[datetime | None]
    # What the source says about itself: description, JSON-LD, per-page title and links.
    meta: Mapped[dict[str, Any]] = Columns.json_object()


class KnowledgeChunk(UuidKey, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        Index(
            "ix_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_knowledge_chunks_tsv_gin", "tsv", postgresql_using="gin"),
        Index("ix_knowledge_chunks_bot_id_state", "bot_id", "state"),
    )

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    headings: Mapped[list[str]] = Columns.text_array()
    location: Mapped[dict[str, Any]] = Columns.json_object()
    # New items stay hidden from the bot until screening approves them.
    state: Mapped[ItemState] = mapped_column(
        Columns.choice(ItemState), server_default=ItemState.HELD.value, default=ItemState.HELD
    )
    screen_reasons: Mapped[list[str]] = Columns.text_array()
    # Title, section path and page or URL (plus an optional model sentence): embedded and
    # searched with the text, never shown on its own.
    context: Mapped[str] = mapped_column(Text, server_default="", default="")
    # The whole heading section around the chunk, when it is small enough to show.
    section_text: Mapped[str | None] = mapped_column(Text)
    # Outgoing links inside the chunk: [{"url": ..., "text": ...}].
    links: Mapped[list[Any]] = Columns.json_array()
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english'::regconfig, ((context || ' '::text) || text))", persisted=True
        ),
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))


class KnowledgeImage(UuidKey, Base):
    __tablename__ = "knowledge_images"
    __table_args__ = (Index("ix_knowledge_images_bot_id_state", "bot_id", "state"),)

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media.id", ondelete="CASCADE"), index=True
    )
    # "figure" (inside a document), "page" (a rendered PDF page) or "upload".
    kind: Mapped[str] = mapped_column(String(16), server_default=text("'figure'"), default="figure")
    caption: Mapped[str | None] = mapped_column(Text)
    ocr_text: Mapped[str | None] = mapped_column(Text)
    location: Mapped[dict[str, Any]] = Columns.json_object()
    # Images start held: screenshots often show things text screening misses.
    state: Mapped[ItemState] = mapped_column(
        Columns.choice(ItemState), server_default=ItemState.HELD.value, default=ItemState.HELD
    )
    screen_reasons: Mapped[list[str]] = Columns.text_array()


class ChunkImage(Base):
    __tablename__ = "chunk_images"

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    image_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_images.id", ondelete="CASCADE"), primary_key=True, index=True
    )


# Knowledge graph --------------------------------------------------------------
#
# Free structure found at ingest (pages, links, JSON-LD, headings, repeated terms).
# Every row belongs to one source and goes when the source is re-ingested or deleted.
# Rows never reach an answer by themselves: retrieval only follows them to approved chunks.


class KnowledgePage(UuidKey, Base):
    """One fetched web page of a URL or crawl source."""

    __tablename__ = "knowledge_pages"
    __table_args__ = (
        UniqueConstraint("source_id", "url"),
        Index("ix_knowledge_pages_bot_id_url_key", "bot_id", "url_key"),
    )

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE")
    )
    # As fetched (chunks carry the same value in location.url) ...
    url: Mapped[str] = mapped_column(Text)
    # ... and normalised (no fragment or trailing slash, lower-case host), to join links on.
    url_key: Mapped[str] = mapped_column(Text)
    canonical: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)


class KnowledgePageLink(UuidKey, Base):
    """A link from a page to another page of the same site, with the words that were linked."""

    __tablename__ = "knowledge_page_links"
    __table_args__ = (Index("ix_knowledge_page_links_bot_id_target_key", "bot_id", "target_key"),)

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_pages.id", ondelete="CASCADE"), index=True
    )
    # Normalised like knowledge_pages.url_key; the target may belong to another source.
    target_key: Mapped[str] = mapped_column(Text)
    anchor_text: Mapped[str] = mapped_column(Text, server_default=text("''"), default="")


class KnowledgeEntity(UuidKey, Base):
    """A named thing: organisation, product, service, page, section, repeated term ..."""

    __tablename__ = "knowledge_entities"
    __table_args__ = (
        UniqueConstraint("source_id", "norm_name", "type"),
        Index("ix_knowledge_entities_bot_id_norm_name", "bot_id", "norm_name"),
        Index(
            "ix_knowledge_entities_norm_name_trgm",
            "norm_name",
            postgresql_using="gin",
            postgresql_ops={"norm_name": "gin_trgm_ops"},
        ),
        Index("ix_knowledge_entities_aliases_gin", "aliases", postgresql_using="gin"),
    )

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    # Set for a page's own entity (its title), so links and anchors lead to the page.
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_pages.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    # scb_core.knowledge.graph.EntityNames.normalise(name); questions are matched on it.
    norm_name: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(32))
    # Other names, normalised the same way (JSON-LD alternateName, link anchor texts, acronyms).
    aliases: Mapped[list[str]] = Columns.text_array()


class KnowledgeEntityMention(Base):
    """An entity named in a chunk."""

    __tablename__ = "knowledge_entity_mentions"

    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_entities.id", ondelete="CASCADE"), primary_key=True
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    count: Mapped[int] = mapped_column(Integer, server_default=text("1"), default=1)


class KnowledgeRelation(UuidKey, Base):
    """`subject predicate object`, e.g. `Detection part_of Managed security`."""

    __tablename__ = "knowledge_relations"

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_entities.id", ondelete="CASCADE"), index=True
    )
    predicate: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_entities.id", ondelete="CASCADE"), index=True
    )
    # The chunk the fact was read from, when there is one (JSON-LD facts have none).
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), index=True
    )
    method: Mapped[RelationMethod] = mapped_column(Columns.choice(RelationMethod))
    # 1 for a stated fact; the number of shared chunks for a co-occurrence.
    weight: Mapped[float] = mapped_column(Float, server_default=text("1"), default=1.0)


class BotTopicSummary(UuidKey, Base):
    __tablename__ = "bot_topic_summaries"

    bot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), unique=True
    )
    summary: Mapped[str] = mapped_column(Text)


# Request log and usage ------------------------------------------------------


class RequestRecord(Base):
    """One row per chat message and per security event (table ``requests``)."""

    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    bot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), index=True
    )
    session_id: Mapped[str | None] = mapped_column(String(64), index=True)
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    ip_hash: Mapped[str] = mapped_column(String(128), index=True)
    country: Mapped[str | None] = mapped_column(String(8))
    kind: Mapped[RequestKind] = mapped_column(Columns.choice(RequestKind))
    label: Mapped[str | None] = mapped_column(String(32))
    event: Mapped[str | None] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(Text)
    reply: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(64))
    score_delta: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    details: Mapped[dict[str, Any]] = Columns.json_object()


class StageUsage(Base):
    """One row per pipeline stage that ran, for visitor traffic and test runs."""

    __tablename__ = "stage_usage"
    __table_args__ = (Index("ix_stage_usage_bot_id_created_at", "bot_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[int | None] = mapped_column(
        ForeignKey("requests.id", ondelete="SET NULL"), index=True
    )
    test_run_result_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("test_run_results.id", ondelete="SET NULL"), index=True
    )
    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    stage: Mapped[UsageStage] = mapped_column(Columns.choice(UsageStage))
    provider_kind: Mapped[str] = mapped_column(String(32))
    model_name: Mapped[str] = mapped_column(String(200))
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    model_requests: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), server_default=text("0"), default=Decimal(0)
    )
    latency_ms: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    is_test: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)


# Playground test sets -------------------------------------------------------


class TestSet(UuidKey, Base):
    __test__ = False
    __tablename__ = "test_sets"

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))


class TestCase(UuidKey, Base):
    __test__ = False
    __tablename__ = "test_cases"

    test_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("test_sets.id", ondelete="CASCADE"), index=True
    )
    question: Mapped[str] = mapped_column(Text)
    history: Mapped[list[Any]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list
    )
    expected_label: Mapped[str] = mapped_column(String(32))
    must_mention: Mapped[list[str]] = Columns.text_array()
    must_not_mention: Mapped[list[str]] = Columns.text_array()


class TestRun(UuidKey, Base):
    __test__ = False
    __tablename__ = "test_runs"

    test_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("test_sets.id", ondelete="SET NULL"), index=True
    )
    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    overrides: Mapped[dict[str, Any]] = Columns.json_object()
    started_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL")
    )
    status: Mapped[TestRunStatus] = mapped_column(
        Columns.choice(TestRunStatus),
        server_default=TestRunStatus.QUEUED.value,
        default=TestRunStatus.QUEUED,
    )
    totals: Mapped[dict[str, Any]] = Columns.json_object()


class TestRunResult(UuidKey, Base):
    __test__ = False
    __tablename__ = "test_run_results"

    test_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("test_runs.id", ondelete="CASCADE"), index=True
    )
    test_case_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("test_cases.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(Text)
    reply: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(32))
    passed: Mapped[bool | None] = mapped_column(Boolean)
    trace: Mapped[dict[str, Any]] = Columns.json_object()


# Bans and exemptions --------------------------------------------------------


class Ban(UuidKey, Base):
    __tablename__ = "bans"
    __table_args__ = (
        CheckConstraint("(scope = 'bot') = (bot_id IS NOT NULL)", name="bot_scope_has_bot"),
        Index(
            "ix_bans_network_gist",
            "network",
            postgresql_using="gist",
            postgresql_ops={"network": "inet_ops"},
        ),
        Index("ix_bans_ip_hash", "ip_hash"),
    )

    network: Mapped[IPv4Network | IPv6Network] = mapped_column(CIDR)
    ip_hash: Mapped[str | None] = mapped_column(String(128))
    scope: Mapped[BanScope] = mapped_column(Columns.choice(BanScope))
    bot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[BanKind] = mapped_column(Columns.choice(BanKind))
    reason: Mapped[str] = mapped_column(Text)
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL")
    )
    flagged_for_permanent: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=False
    )
    evidence_request_ids: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), server_default=text("'{}'"), default=list
    )
    # The scored events behind an automatic ban (BanSignal.model_dump(mode="json")).
    signals: Mapped[list[Any]] = Columns.json_array()
    # Lifted as a mistake: no longer counts towards escalation or the permanent flag.
    false_positive: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=False
    )
    lift_note: Mapped[str | None] = mapped_column(Text)
    lifted_at: Mapped[datetime | None]


class IpExemption(UuidKey, Base):
    __tablename__ = "ip_exemptions"

    network: Mapped[IPv4Network | IPv6Network] = mapped_column(CIDR, unique=True)
    note: Mapped[str] = mapped_column(Text, server_default=text("''"), default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL")
    )


# Settings and signing keys --------------------------------------------------


class SettingEntry(Base):
    """One install-wide setting stored as JSON (table ``settings``)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)


class SigningKeyRecord(Base):
    """A token signing key; the secret is sealed with SecretBox (table ``signing_keys``)."""

    __tablename__ = "signing_keys"

    kid: Mapped[str] = mapped_column(Text, primary_key=True)
    secret: Mapped[bytes] = mapped_column(LargeBinary)
    retired_at: Mapped[datetime | None] = mapped_column(index=True)
