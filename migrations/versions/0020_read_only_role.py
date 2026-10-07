"""A Read-only role: sees everything (except Settings), changes nothing.

Revision ID: 0020
Revises: 0019
Create Date: 2026-10-08
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "role IN ('super_admin', 'admin', 'inventory_manager', 'read_only')"
OLD_ROLES = "role IN ('super_admin', 'admin', 'inventory_manager')"


def upgrade() -> None:
    op.drop_constraint("role_valid", "users", type_="check")
    op.create_check_constraint("role_valid", "users", ROLES)


def downgrade() -> None:
    # The old schema has no read-only role: those accounts are disabled (never given more
    # rights) and become inventory managers in name only; a super admin re-enables them.
    op.execute("UPDATE users SET is_active = false, role = 'inventory_manager' WHERE role = 'read_only'")
    op.drop_constraint("role_valid", "users", type_="check")
    op.create_check_constraint("role_valid", "users", OLD_ROLES)
