"""Internal notes on orders and shipments: private reminders (never in agreements, Asana, emails
or exports), with who saved them last and when. Only adds columns.

Revision ID: 0054
Revises: 0053
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("purchase_orders", "shipments"):
        op.add_column(table, sa.Column("internal_notes", sa.Text(), nullable=True))
        op.add_column(table, sa.Column("internal_notes_by", sa.String(320), nullable=True))
        op.add_column(table, sa.Column("internal_notes_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    for table in ("shipments", "purchase_orders"):
        op.drop_column(table, "internal_notes_at")
        op.drop_column(table, "internal_notes_by")
        op.drop_column(table, "internal_notes")
