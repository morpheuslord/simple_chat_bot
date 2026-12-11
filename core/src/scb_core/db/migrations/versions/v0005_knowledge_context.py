"""Knowledge chunks keep their context, section and links; sources keep page metadata.

- `knowledge_chunks.context`: the title, section path and page or URL line that is
  embedded with the chunk. Full-text search now covers it too, so `tsv` is rebuilt
  from `context || ' ' || text`.
- `knowledge_chunks.section_text`: the heading section around a chunk, when it is
  small enough to hand to the answer model.
- `knowledge_chunks.links`: outgoing links inside the chunk, `[{"url", "text"}]`.
- `knowledge_sources.meta`: description, JSON-LD and per-page title and links.
- `knowledge_images.kind`: `figure`, `page` (a rendered PDF page) or `upload`.

Existing rows get empty values; re-ingesting a source fills them.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-11 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TSV_INDEX = "ix_knowledge_chunks_tsv_gin"


def _replace_tsv(expression: str) -> None:
    op.drop_index(TSV_INDEX, table_name="knowledge_chunks", postgresql_using="gin")
    op.drop_column("knowledge_chunks", "tsv")
    op.add_column(
        "knowledge_chunks",
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(expression, persisted=True),
            nullable=False,
        ),
    )
    op.create_index(TSV_INDEX, "knowledge_chunks", ["tsv"], unique=False, postgresql_using="gin")


def upgrade() -> None:
    op.add_column(
        "knowledge_sources",
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("context", sa.Text(), server_default=sa.text("''"), nullable=False),
    )
    op.add_column("knowledge_chunks", sa.Column("section_text", sa.Text(), nullable=True))
    op.add_column(
        "knowledge_chunks",
        sa.Column(
            "links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "knowledge_images",
        sa.Column("kind", sa.String(length=16), server_default=sa.text("'figure'"), nullable=False),
    )
    _replace_tsv("to_tsvector('english'::regconfig, ((context || ' '::text) || text))")


def downgrade() -> None:
    _replace_tsv("to_tsvector('english'::regconfig, text)")
    op.drop_column("knowledge_images", "kind")
    op.drop_column("knowledge_chunks", "links")
    op.drop_column("knowledge_chunks", "section_text")
    op.drop_column("knowledge_chunks", "context")
    op.drop_column("knowledge_sources", "meta")
