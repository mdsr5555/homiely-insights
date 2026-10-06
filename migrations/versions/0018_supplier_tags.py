"""Supplier tags (many-to-many) and supplier entries in the activity log.

Revision ID: 0018
Revises: 0017
Create Date: 2026-10-11
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "supplier_tags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "supplier_tag_links",
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tag_id", sa.Integer(), sa.ForeignKey("supplier_tags.id", ondelete="CASCADE"), primary_key=True),
    )
    # The activity log can now hold entries about a supplier (with no order).
    op.alter_column("activities", "order_id", existing_type=sa.Integer(), nullable=True)
    op.add_column(
        "activities", sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id", ondelete="CASCADE"))
    )
    op.create_index("ix_activities_supplier", "activities", ["supplier_id"])


def downgrade() -> None:
    op.drop_index("ix_activities_supplier", table_name="activities")
    op.drop_column("activities", "supplier_id")
    op.execute("DELETE FROM activities WHERE order_id IS NULL")
    op.alter_column("activities", "order_id", existing_type=sa.Integer(), nullable=False)
    op.drop_table("supplier_tag_links")
    op.drop_table("supplier_tags")
