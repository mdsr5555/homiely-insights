"""Expenses → Export no longer remembers the columns (it always opens on the default ones), so the
table that kept them goes.

Revision ID: 0100
Revises: 0099
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_table("expense_export_columns")


def downgrade():
    op.create_table(
        "expense_export_columns",
        sa.Column("dataset", sa.String(40), primary_key=True),
        sa.Column("columns", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
