"""Two-factor sign-in becomes optional, with a per-user `totp_required` flag.

Existing admins get `false`. Until now every admin had to enrol at their
first sign-in, so the ones that exist already have a TOTP secret and keep
being asked for their code: the flag only matters for people who have not
enrolled. Whoever manages users can switch it on per person, and the
install-wide "require two-factor for every user" setting (a row in
`settings`) covers everyone at once.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-10 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "admins",
        sa.Column("totp_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    # The install-wide `require_totp` row in `settings` is left alone: older
    # versions ignore it, and it is back in force after the next upgrade.
    op.drop_column("admins", "totp_required")
