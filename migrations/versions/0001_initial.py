"""Initial schema: all tables from PLAN.md section 6.

Revision ID: 0001
Revises:
Create Date: 2026-10-02
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(200), nullable=False, unique=True),
        sa.Column("sku_prefix", sa.String(50)),
        sa.Column("lead_time_days", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("safety_days", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("target_cover_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("notes", sa.Text()),
    )

    op.create_table(
        "skus",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id")),
        sa.Column("seller_sku", sa.String(100), nullable=False, unique=True),
        sa.Column("asin", sa.String(20)),
        sa.Column("fnsku", sa.String(20)),
        sa.Column("title", sa.Text()),
        sa.Column("variant_label", sa.String(200)),
        sa.Column("ean", sa.String(20)),
        sa.Column("pack_qty", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
    )

    op.create_table(
        "inventory_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fulfillable", sa.Integer(), nullable=False),
        sa.Column("fc_processing", sa.Integer(), nullable=False),
        sa.Column("fc_transshipment", sa.Integer(), nullable=False),
        sa.Column("pending_customer_orders", sa.Integer(), nullable=False),
        sa.Column("inbound_working", sa.Integer(), nullable=False),
        sa.Column("inbound_shipped", sa.Integer(), nullable=False),
        sa.Column("inbound_receiving", sa.Integer(), nullable=False),
        sa.Column("unfulfillable", sa.Integer(), nullable=False),
        sa.CheckConstraint("marketplace IN ('UK', 'FR')", name="marketplace_valid"),
    )
    op.create_index(
        "ix_inventory_snapshots_sku_mkt_time",
        "inventory_snapshots",
        ["sku_id", "marketplace", "captured_at"],
    )

    op.create_table(
        "daily_sales",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("orders", sa.Integer(), nullable=False),
        sa.Column("revenue", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.UniqueConstraint("sku_id", "marketplace", "date", name="uq_daily_sales_sku_mkt_date"),
        sa.CheckConstraint("marketplace IN ('UK', 'FR')", name="marketplace_valid"),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    op.create_table(
        "storage_movements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("destination", sa.String(2)),
        sa.Column("note", sa.Text()),
        sa.CheckConstraint(
            "type IN ('count', 'adjust', 'sent_to_amazon', 'received')", name="type_valid"
        ),
        sa.CheckConstraint(
            "destination IS NULL OR destination IN ('UK', 'FR')", name="destination_valid"
        ),
    )
    op.create_index(
        "ix_storage_movements_sku_time", "storage_movements", ["sku_id", "created_at"]
    )

    op.create_table(
        "shipments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference", sa.String(100), nullable=False),
        sa.Column("supplier", sa.String(200)),
        sa.Column("ship_date", sa.Date()),
        sa.Column("eta", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
        sa.Column("notes", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "status IN ('planned', 'in_transit', 'arrived', 'cancelled')", name="status_valid"
        ),
    )

    op.create_table(
        "shipment_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "shipment_id",
            sa.Integer(),
            sa.ForeignKey("shipments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("destination", sa.String(10), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "destination IN ('UK_FBA', 'FR_FBA', 'STORAGE')", name="destination_valid"
        ),
    )

    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job", sa.String(50), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("rows", sa.Integer()),
        sa.Column("error", sa.Text()),
    )
    op.create_index("ix_sync_runs_job_started", "sync_runs", ["job", "started_at"])


def downgrade() -> None:
    op.drop_table("sync_runs")
    op.drop_table("shipment_lines")
    op.drop_table("shipments")
    op.drop_table("storage_movements")
    op.drop_table("users")
    op.drop_table("daily_sales")
    op.drop_table("inventory_snapshots")
    op.drop_table("skus")
    op.drop_table("products")
