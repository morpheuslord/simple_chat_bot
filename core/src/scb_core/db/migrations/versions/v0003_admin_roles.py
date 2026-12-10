"""Dashboard users get a role and a per-area access map.

Every admin that exists before this migration becomes an `owner`, so nobody
loses access on upgrade. After that, new rows default to `viewer`, the
smallest preset. `permissions` is `{area: level}` and only matters for the
`custom` role.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLES = ("owner", "editor", "viewer", "custom")


def upgrade() -> None:
    # The 'owner' default fills the existing rows; it is swapped for 'viewer' right after.
    op.add_column(
        "admins",
        sa.Column("role", sa.String(length=32), server_default=sa.text("'owner'"), nullable=False),
    )
    allowed = ", ".join(f"'{r}'" for r in _ROLES)
    op.create_check_constraint(op.f("ck_admins_adminrole"), "admins", f"role IN ({allowed})")
    op.alter_column("admins", "role", server_default=sa.text("'viewer'"))
    op.add_column(
        "admins",
        sa.Column(
            "permissions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("admins", "permissions")
    op.drop_constraint(op.f("ck_admins_adminrole"), "admins", type_="check")
    op.drop_column("admins", "role")
