"""A light knowledge graph per source: pages, page links, entities, mentions, relations.

- `knowledge_pages`: each fetched page of a URL or crawl source (url, normalised
  `url_key`, canonical, title, description).
- `knowledge_page_links`: page -> page links inside the site, with the anchor text.
- `knowledge_entities`: named things (JSON-LD items, page titles, headings, repeated
  terms and acronyms), with a normalised name and normalised aliases. `pg_trgm`
  (shipped with Postgres, a trusted extension) indexes the name for fuzzy matching.
- `knowledge_entity_mentions`: which chunks name which entity.
- `knowledge_relations`: subject, predicate, object, the chunk it was read from and
  how it was found (`json_ld`, `heading`, `link`, `cooccurrence`, `llm`).

Every row hangs off its source (and, where it has one, its chunk) with ON DELETE
CASCADE, so re-ingesting or deleting a source never leaves stale graph rows. The
tables start empty; sources fill them when they are next ingested.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11 18:00:00
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column[Any]]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _owner_keys(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f(f"fk_{table}_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["knowledge_sources.id"],
            name=op.f(f"fk_{table}_source_id_knowledge_sources"),
            ondelete="CASCADE",
        ),
    ]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "knowledge_pages",
        _id(),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("url_key", sa.Text(), nullable=False),
        sa.Column("canonical", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_timestamps(),
        *_owner_keys("knowledge_pages"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_pages")),
        sa.UniqueConstraint("source_id", "url", name=op.f("uq_knowledge_pages_source_id_url")),
    )
    op.create_index(
        "ix_knowledge_pages_bot_id_url_key", "knowledge_pages", ["bot_id", "url_key"], unique=False
    )

    op.create_table(
        "knowledge_page_links",
        _id(),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("page_id", sa.UUID(), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("anchor_text", sa.Text(), server_default=sa.text("''"), nullable=False),
        *_timestamps(),
        *_owner_keys("knowledge_page_links"),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["knowledge_pages.id"],
            name=op.f("fk_knowledge_page_links_page_id_knowledge_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_page_links")),
    )
    op.create_index(
        "ix_knowledge_page_links_bot_id_target_key",
        "knowledge_page_links",
        ["bot_id", "target_key"],
        unique=False,
    )
    op.create_index(
        op.f("ix_knowledge_page_links_page_id"), "knowledge_page_links", ["page_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_page_links_source_id"),
        "knowledge_page_links",
        ["source_id"],
        unique=False,
    )

    op.create_table(
        "knowledge_entities",
        _id(),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("page_id", sa.UUID(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("norm_name", sa.String(length=200), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column(
            "aliases", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        *_timestamps(),
        *_owner_keys("knowledge_entities"),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["knowledge_pages.id"],
            name=op.f("fk_knowledge_entities_page_id_knowledge_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_entities")),
        sa.UniqueConstraint(
            "source_id",
            "norm_name",
            "type",
            name=op.f("uq_knowledge_entities_source_id_norm_name_type"),
        ),
    )
    op.create_index(
        "ix_knowledge_entities_bot_id_norm_name",
        "knowledge_entities",
        ["bot_id", "norm_name"],
        unique=False,
    )
    op.create_index(
        "ix_knowledge_entities_norm_name_trgm",
        "knowledge_entities",
        ["norm_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"norm_name": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_knowledge_entities_aliases_gin",
        "knowledge_entities",
        ["aliases"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_knowledge_entities_page_id"), "knowledge_entities", ["page_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_entities_source_id"), "knowledge_entities", ["source_id"], unique=False
    )

    op.create_table(
        "knowledge_entity_mentions",
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("chunk_id", sa.UUID(), nullable=False),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("count", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["knowledge_entities.id"],
            name=op.f("fk_knowledge_entity_mentions_entity_id_knowledge_entities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["knowledge_chunks.id"],
            name=op.f("fk_knowledge_entity_mentions_chunk_id_knowledge_chunks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_knowledge_entity_mentions_bot_id_bots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("entity_id", "chunk_id", name=op.f("pk_knowledge_entity_mentions")),
    )
    op.create_index(
        op.f("ix_knowledge_entity_mentions_chunk_id"),
        "knowledge_entity_mentions",
        ["chunk_id"],
        unique=False,
    )

    op.create_table(
        "knowledge_relations",
        _id(),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=False),
        sa.Column("predicate", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("chunk_id", sa.UUID(), nullable=True),
        sa.Column(
            "method",
            sa.Enum(
                "json_ld",
                "heading",
                "link",
                "cooccurrence",
                "llm",
                name="relationmethod",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("weight", sa.Float(), server_default=sa.text("1"), nullable=False),
        *_timestamps(),
        *_owner_keys("knowledge_relations"),
        sa.ForeignKeyConstraint(
            ["subject_id"],
            ["knowledge_entities.id"],
            name=op.f("fk_knowledge_relations_subject_id_knowledge_entities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["knowledge_entities.id"],
            name=op.f("fk_knowledge_relations_object_id_knowledge_entities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["knowledge_chunks.id"],
            name=op.f("fk_knowledge_relations_chunk_id_knowledge_chunks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_relations")),
    )
    for column in ("chunk_id", "object_id", "source_id", "subject_id"):
        op.create_index(
            op.f(f"ix_knowledge_relations_{column}"),
            "knowledge_relations",
            [column],
            unique=False,
        )


def downgrade() -> None:
    op.drop_table("knowledge_relations")
    op.drop_table("knowledge_entity_mentions")
    op.drop_table("knowledge_entities")
    op.drop_table("knowledge_page_links")
    op.drop_table("knowledge_pages")
    # pg_trgm is left installed, like `vector`: other objects may use it.
