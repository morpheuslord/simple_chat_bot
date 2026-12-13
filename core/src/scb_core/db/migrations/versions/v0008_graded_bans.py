"""Graded bans: the evidence behind a ban and lifts marked as mistakes.

- `bans.signals`: the scored events behind an automatic ban (event,
  strength, points, when), as a JSON list. Existing bans get an empty list.
- `bans.false_positive`: the ban was lifted as a mistake, so it no longer
  counts towards escalation or the permanent flag. Existing bans are false.
- `bans.lift_note`: the admin's note when lifting a ban as a mistake.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "bans",
        sa.Column(
            "signals",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "bans",
        sa.Column("false_positive", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("bans", sa.Column("lift_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("bans", "lift_note")
    op.drop_column("bans", "false_positive")
    op.drop_column("bans", "signals")
