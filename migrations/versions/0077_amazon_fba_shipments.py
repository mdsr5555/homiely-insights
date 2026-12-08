"""Shipments → Amazon shipments: every FBA inbound shipment Amazon has (UK and FR), synced from
the Fulfillment Inbound API twice a day, with its SKU lines. Read-only in the app; its own
tables, separate from the Overview's short-lived cache (amazon_inbound_shipments).

Revision ID: 0077
Revises: 0076
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_fba_shipments",
        sa.Column("fba_id", sa.String(20), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False, index=True),
        sa.Column("name", sa.String(300)),
        sa.Column("fc_code", sa.String(10)),
        sa.Column("status", sa.String(30), index=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("window_start", sa.Date()),
        sa.Column("window_end", sa.Date()),
        sa.Column("shipped_on", sa.Date()),
        sa.Column("receiving_on", sa.Date()),
        sa.Column("closed_on", sa.Date()),
        sa.Column("carrier", sa.String(120)),
        sa.Column("tracking_kind", sa.String(10)),
        sa.Column("has_tracking", sa.Boolean()),
        sa.Column("tracking_numbers", sa.Text()),
        sa.Column("pro_number", sa.String(120)),
        sa.Column("bol_number", sa.String(120)),
        sa.Column("cartons", sa.Integer()),
        sa.Column("units_shipped", sa.Integer()),
        sa.Column("units_received", sa.Integer()),
        sa.Column("plan_id", sa.String(80)),
        sa.Column("api_shipment_id", sa.String(80)),
        sa.Column("source", sa.String(12), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "amazon_fba_shipment_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fba_id", sa.String(20), sa.ForeignKey("amazon_fba_shipments.fba_id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("seller_sku", sa.String(100), nullable=False),
        sa.Column("fnsku", sa.String(20)),
        sa.Column("quantity_shipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quantity_received", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_table("amazon_fba_shipment_items")
    op.drop_table("amazon_fba_shipments")
