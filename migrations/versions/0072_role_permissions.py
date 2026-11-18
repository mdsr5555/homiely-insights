"""Editable role permissions (Access Management -> Roles & permissions): which permissions each
role has, stored and seeded from today's defaults (app/services/permissions.py), and a log of every
change. The Super admin role isn't stored: it always has everything.

Today's defaults include the fix that admins see the Amazon and eBay reports read-only (no
product cost, postage, storage cost or saved report changes): those permissions are super admins'.

Revision ID: 0072
Revises: 0071
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade():
    table = op.create_table(
        "role_permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("role", sa.String(30), nullable=False),
        sa.Column("permission", sa.String(80), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("role", "permission", name="uq_role_permission"),
    )
    op.create_table(
        "permission_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("role", sa.String(30), nullable=False),
        sa.Column("permission", sa.String(80), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("reset", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_name", sa.String(320), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_permission_changes_changed_at", "permission_changes", ["changed_at"])
    from app.services.permissions import CATALOGUE, EDITABLE_ROLES, FIXED
    op.bulk_insert(table, [{"role": role, "permission": p.name, "granted": role in p.roles}
                           for role in EDITABLE_ROLES for p in CATALOGUE if p.name not in FIXED])
    print(f"0072 Roles & permissions: {len(EDITABLE_ROLES)} roles seeded from the defaults.")


def downgrade():
    op.drop_index("ix_permission_changes_changed_at", table_name="permission_changes")
    op.drop_table("permission_changes")
    op.drop_table("role_permissions")
