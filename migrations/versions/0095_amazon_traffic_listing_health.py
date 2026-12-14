"""Sales & Traffic and Listing Health: Amazon's Sales and Traffic report by day (account totals and
by child ASIN) and each listing's state from the Listings Items API by day. No buyer data.

Revision ID: 0095
Revises: 0094
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None


def _traffic():
    return [sa.Column("sessions", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("page_views", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("buy_box_pct", sa.Numeric(6, 2)),
            sa.Column("units", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("order_items", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("sales", sa.Numeric(12, 2), nullable=False, server_default="0")]


def upgrade():
    op.create_table(
        "amazon_traffic_days",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        *_traffic(),
        sa.Column("currency", sa.String(3)),
        sa.Column("asins_loaded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("marketplace", "date", name="uq_amazon_traffic_days"),
    )
    op.create_table(
        "amazon_traffic",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("asin", sa.String(20), nullable=False),
        sa.Column("parent_asin", sa.String(20)),
        *_traffic(),
        sa.UniqueConstraint("marketplace", "date", "asin", name="uq_amazon_traffic"),
    )
    op.create_index("ix_amazon_traffic_day", "amazon_traffic", ["marketplace", "date"])
    op.create_table(
        "amazon_listing_health",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("seller_sku", sa.String(200), nullable=False),
        sa.Column("asin", sa.String(20)),
        sa.Column("status", sa.String(100), nullable=False, server_default=""),
        sa.Column("found", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("title", sa.Text()),
        *[sa.Column(name, sa.Integer(), nullable=False, server_default="0")
          for name in ("title_length", "bullets", "description_length", "images", "keywords_bytes")],
        sa.Column("price", sa.Numeric(12, 2)),
        sa.Column("errors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warnings", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("issues", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("snapshot_date", "marketplace", "seller_sku", name="uq_amazon_listing_health"),
    )
    op.create_index("ix_amazon_listing_health_day", "amazon_listing_health", ["marketplace", "snapshot_date"])


def downgrade():
    op.drop_index("ix_amazon_listing_health_day", table_name="amazon_listing_health")
    op.drop_table("amazon_listing_health")
    op.drop_index("ix_amazon_traffic_day", table_name="amazon_traffic")
    op.drop_table("amazon_traffic")
    op.drop_table("amazon_traffic_days")
