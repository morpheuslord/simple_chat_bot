"""Session activity and route, and two-factor recovery codes.

- `admin_sessions.last_seen_at`: when the session was last used (moved
  forward at most once a minute). Sessions idle for longer than the idle
  timeout end. Existing sessions start from the time of the upgrade.
- `admin_sessions.route`: `local` (the LAN listener) or `console` (the
  console tunnel), recorded at sign-in. Existing sessions are `local`.
- `admin_recovery_codes`: single-use recovery codes for two-factor sign-in,
  stored only as keyed hashes and removed when used. They go with their admin.

`created_at` already exists on every table, so the sessions keep theirs.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-12 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "admin_sessions",
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "admin_sessions",
        sa.Column("route", sa.String(length=32), server_default=sa.text("'local'"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_admin_sessions_sessionroute"), "admin_sessions", "route IN ('local', 'console')"
    )
    op.create_table(
        "admin_recovery_codes",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("admin_id", sa.UUID(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["admins.id"],
            name=op.f("fk_admin_recovery_codes_admin_id_admins"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_recovery_codes")),
        sa.UniqueConstraint(
            "admin_id", "code_hash", name=op.f("uq_admin_recovery_codes_admin_id_code_hash")
        ),
    )


def downgrade() -> None:
    op.drop_table("admin_recovery_codes")
    op.drop_constraint(op.f("ck_admin_sessions_sessionroute"), "admin_sessions", type_="check")
    op.drop_column("admin_sessions", "route")
    op.drop_column("admin_sessions", "last_seen_at")
