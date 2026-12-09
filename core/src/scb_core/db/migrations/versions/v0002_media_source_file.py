"""Uploaded knowledge files get their own media kind.

The admin API records each uploaded source file as a `media` row of kind
`source_file`; the worker finds it through the source's `settings.media_id`.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09 21:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = ("logo", "bubble_icon", "knowledge_image")
_AFTER = (*_BEFORE, "source_file")


def _kind_check(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_media_mediakind"), "media", type_="check")
    allowed = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint(op.f("ck_media_mediakind"), "media", f"kind IN ({allowed})")


def upgrade() -> None:
    _kind_check(_AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM media WHERE kind = 'source_file'")
    _kind_check(_BEFORE)
