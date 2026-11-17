"""Shipments saved for later (Draft): the new shipment form as posted, nothing else, so a draft
counts nowhere until it's created.

Revision ID: 0070
Revises: 0069
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "shipment_drafts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=True),
        sa.Column("form", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("saved_by_name", sa.String(320), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_shipment_drafts_order_id", "shipment_drafts", ["order_id"])


def downgrade():
    op.drop_index("ix_shipment_drafts_order_id", table_name="shipment_drafts")
    op.drop_table("shipment_drafts")
