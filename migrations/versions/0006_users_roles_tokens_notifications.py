"""User names and roles, set-password links, and notifications.

Every existing account becomes a super admin.

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-05
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "role IN ('super_admin', 'admin', 'inventory_manager')"


def upgrade() -> None:
    op.add_column("users", sa.Column("name", sa.String(200)))
    op.add_column(
        "users",
        sa.Column("role", sa.String(20), nullable=False, server_default="inventory_manager"),
    )
    op.add_column(
        "users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_check_constraint("role_valid", "users", ROLES)
    # Invited users have no password until they set one.
    op.alter_column("users", "password_hash", existing_type=sa.String(255), nullable=True)
    op.execute("UPDATE users SET role = 'super_admin'")

    op.create_table(
        "user_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("purpose", sa.String(10), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("purpose IN ('invite', 'reset')", name="purpose_valid"),
    )
    op.create_index("ix_user_tokens_user", "user_tokens", ["user_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "recipient_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("subject_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('password_reset_request')", name="kind_valid"),
    )
    op.create_index("ix_notifications_recipient", "notifications", ["recipient_id", "read_at"])


def downgrade() -> None:
    op.drop_table("notifications")
    op.drop_table("user_tokens")
    op.execute("DELETE FROM users WHERE password_hash IS NULL")
    op.alter_column("users", "password_hash", existing_type=sa.String(255), nullable=False)
    op.drop_constraint("role_valid", "users", type_="check")
    op.drop_column("users", "session_version")
    op.drop_column("users", "role")
    op.drop_column("users", "name")
