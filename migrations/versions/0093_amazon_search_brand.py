"""Search & Brand: Brand Analytics' Search Query Performance and Search Catalog Performance reports
(by week), which weeks were read, and Amazon Ads' search term report (by day). No buyer data.

Revision ID: 0093
Revises: 0092
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def _counts(*names):
    return [sa.Column(name, sa.Integer(), nullable=False, server_default="0") for name in names]


def upgrade():
    op.create_table(
        "amazon_search_queries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("asin", sa.String(20), nullable=False),
        sa.Column("search_query", sa.Text(), nullable=False),
        sa.Column("query_rank", sa.Integer()),
        *_counts("query_volume", "total_impressions", "asin_impressions", "total_clicks", "asin_clicks", "total_cart_adds",
                 "asin_cart_adds", "total_purchases", "asin_purchases"),
        sa.Column("total_click_price", sa.Numeric(12, 2)),
        sa.Column("asin_click_price", sa.Numeric(12, 2)),
        sa.Column("currency", sa.String(3)),
        sa.UniqueConstraint("marketplace", "start_date", "asin", "search_query", name="uq_amazon_search_queries"),
    )
    op.create_index("ix_amazon_search_queries_week", "amazon_search_queries", ["marketplace", "start_date"])
    op.create_table(
        "amazon_search_catalog",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("asin", sa.String(20), nullable=False),
        *_counts("impressions", "clicks", "cart_adds", "purchases"),
        sa.Column("sales", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3)),
        sa.UniqueConstraint("marketplace", "start_date", "asin", name="uq_amazon_search_catalog"),
    )
    op.create_table(
        "amazon_search_loads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("report", sa.String(10), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("marketplace", "report", "start_date", name="uq_amazon_search_loads"),
    )
    op.create_table(
        "amazon_ads_search_terms",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("amazon_ads_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("search_term", sa.Text(), nullable=False),
        sa.Column("keyword", sa.Text(), nullable=False, server_default=""),
        sa.Column("match_type", sa.String(40), nullable=False, server_default=""),
        sa.Column("campaign", sa.String(300), nullable=False, server_default=""),
        *_counts("impressions", "clicks"),
        sa.Column("cost", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("sales", sa.Numeric(12, 2), nullable=False, server_default="0"),
        *_counts("orders", "units"),
        sa.Column("currency", sa.String(3), nullable=False),
    )
    op.create_index("ix_amazon_ads_search_terms_day", "amazon_ads_search_terms", ["profile_id", "date"])


def downgrade():
    op.drop_index("ix_amazon_ads_search_terms_day", table_name="amazon_ads_search_terms")
    op.drop_table("amazon_ads_search_terms")
    op.drop_table("amazon_search_loads")
    op.drop_table("amazon_search_catalog")
    op.drop_index("ix_amazon_search_queries_week", table_name="amazon_search_queries")
    op.drop_table("amazon_search_queries")
