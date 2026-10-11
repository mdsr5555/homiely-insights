"""An "HR" role: HR Management only (app/services/permissions.py says what each role may do).

Revision ID: 0038
Revises: 0037
Create Date: 2026-10-10
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "role IN ('super_admin', 'admin', 'inventory_manager', 'hr', 'read_only')"
OLD_ROLES = "role IN ('super_admin', 'admin', 'inventory_manager', 'read_only')"


def upgrade() -> None:
    op.drop_constraint("role_valid", "users", type_="check")
    op.create_check_constraint("role_valid", "users", ROLES)


def downgrade() -> None:
    # The old schema has no HR role: those accounts are disabled (never given more rights) and
    # become read-only in name; a super admin gives them a role again.
    op.execute("UPDATE users SET is_active = false, role = 'read_only' WHERE role = 'hr'")
    op.drop_constraint("role_valid", "users", type_="check")
    op.create_check_constraint("role_valid", "users", OLD_ROLES)
