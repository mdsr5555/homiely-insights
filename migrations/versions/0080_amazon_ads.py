"""Amazon Ads API: the connection (encrypted token), advertising profiles (UK, FR) and daily
report rows per ad product (SP by advertised SKU, SB and SD by campaign).

Revision ID: 0080
Revises: 0079
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_ads_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="connected"),
        sa.Column("tokens", sa.Text(), nullable=False, server_default=""),
        sa.Column("connected_by", sa.String(320)),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
        sa.Column("last_sync_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('connected','reconnect_required','disconnected')", name="amazon_ads_status_valid"),
    )
    op.create_table(
        "amazon_ads_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("country_code", sa.String(4), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("name", sa.String(200)),
        sa.Column("account_type", sa.String(20)),
        sa.Column("marketplace", sa.String(2)),
        sa.Column("selected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("synced_from", sa.Date()),
        sa.Column("synced_to", sa.Date()),
    )
    op.create_table(
        "amazon_ads_daily",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("amazon_ads_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ad_product", sa.String(2), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("seller_sku", sa.String(200), nullable=False, server_default=""),
        sa.Column("asin", sa.String(20)),
        sa.Column("campaign", sa.String(300), nullable=False, server_default=""),
        sa.Column("impressions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("clicks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("sales", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("orders", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("units", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.UniqueConstraint("profile_id", "ad_product", "date", "seller_sku", "campaign", name="uq_amazon_ads_daily"),
        sa.CheckConstraint("ad_product IN ('SP','SB','SD')", name="amazon_ads_product_valid"),
    )
    op.create_index("ix_amazon_ads_daily_day", "amazon_ads_daily", ["profile_id", "date"])


def downgrade():
    op.drop_index("ix_amazon_ads_daily_day", table_name="amazon_ads_daily")
    op.drop_table("amazon_ads_daily")
    op.drop_table("amazon_ads_profiles")
    op.drop_table("amazon_ads_connections")
