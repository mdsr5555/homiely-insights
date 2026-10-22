"""Shipment legs: when a super admin moved a received destination back (e.g. Received → In
transit), the time its receipt was reversed. Its units count in Transit again (even on a
completed order) and the order page notes it, until it's received again. Only adds an empty
column: nothing existing changes.

Revision ID: 0067
Revises: 0066
Create Date: 2026-10-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("shipment_legs", sa.Column("receipt_reversed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("shipment_legs") as batch:
        batch.drop_column("receipt_reversed_at")
