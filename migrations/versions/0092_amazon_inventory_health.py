"""Amazon inventory health: Amazon's Manage Inventory Health report (by day, kept 90 days) and its
stranded inventory report, for Reports → Amazon → Inventory Health. No buyer data.

Revision ID: 0092
Revises: 0091
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_inventory_health",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="SET NULL")),
        sa.Column("seller_sku", sa.String(200), nullable=False),
        sa.Column("asin", sa.String(20)),
        sa.Column("fnsku", sa.String(20)),
        *[sa.Column(name, sa.Integer(), nullable=False, server_default="0") for name in (
            "available", "inbound", "reserved", "unfulfillable", "age_0_90", "age_91_180", "age_181_270", "age_271_365",
            "age_366_plus", "units_t30", "units_t90")],
        sa.Column("sell_through", sa.Numeric(10, 2)),
        sa.Column("days_of_supply", sa.Integer()),
        sa.Column("weeks_cover_t90", sa.Numeric(10, 1)),
        sa.Column("excess", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_cost_next_month", sa.Numeric(12, 2)),
        sa.Column("ais_units", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ais_estimated", sa.Numeric(12, 2)),
        sa.Column("recommended_action", sa.String(120)),
        sa.Column("recommended_removal", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("recommended_price", sa.Numeric(12, 2)),
        sa.Column("alert", sa.String(120)),
        sa.Column("health_status", sa.String(80)),
        sa.Column("min_level", sa.Integer()),
        sa.Column("low_fee_applied", sa.Boolean()),
        sa.Column("your_price", sa.Numeric(12, 2)),
        sa.Column("currency", sa.String(3)),
        sa.Column("storage_type", sa.String(40)),
        sa.UniqueConstraint("snapshot_date", "marketplace", "seller_sku", name="uq_amazon_inventory_health"),
    )
    op.create_index("ix_amazon_inventory_health_day", "amazon_inventory_health", ["marketplace", "snapshot_date"])
    op.create_table(
        "amazon_stranded",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="SET NULL")),
        sa.Column("seller_sku", sa.String(200), nullable=False),
        sa.Column("asin", sa.String(20)),
        sa.Column("date_stranded", sa.Date()),
        sa.Column("reason", sa.Text()),
        sa.Column("primary_action", sa.String(200)),
        sa.Column("status", sa.String(120)),
        sa.Column("fulfillable", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unfulfillable", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reserved", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_amazon_stranded_market", "amazon_stranded", ["marketplace"])


def downgrade():
    op.drop_index("ix_amazon_stranded_market", table_name="amazon_stranded")
    op.drop_table("amazon_stranded")
    op.drop_index("ix_amazon_inventory_health_day", table_name="amazon_inventory_health")
    op.drop_table("amazon_inventory_health")
