"""eBay Promoted Listings (Marketing API reports): campaigns, each month's ad spend (per sale for
cost per sale, per campaign and listing for cost per click), the month's read status and totals,
and the calls made to the rate-limited report API. Only adds.

Revision ID: 0057
Revises: 0056
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ebay_ad_campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False, index=True),
        sa.Column("campaign_ref", sa.String(100), nullable=False),
        sa.Column("name", sa.String(300), nullable=False, server_default=""),
        sa.Column("funding_model", sa.String(30), nullable=False, server_default=""),
        sa.Column("status", sa.String(30), nullable=False, server_default=""),
        sa.Column("marketplace", sa.String(30), nullable=False, server_default=""),
        sa.Column("bid_percentage", sa.Numeric(7, 2)),
        sa.Column("daily_budget", sa.Numeric(12, 2)),
        sa.Column("budget_currency", sa.String(3)),
        sa.Column("start_date", sa.DateTime(timezone=True)),
        sa.Column("end_date", sa.DateTime(timezone=True)),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("account_id", "campaign_ref", name="uq_ebay_ad_campaign"),
    )
    op.create_table(
        "ebay_ad_months",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False, index=True),
        sa.Column("month", sa.Date(), nullable=False, index=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("final", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("fetched_at", sa.DateTime(timezone=True)),
        sa.Column("cps_source", sa.String(20), nullable=False, server_default=""),
        sa.Column("cps_total", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("cpc_total", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("pending_tasks", sa.Text()),
        sa.Column("error", sa.Text()),
        sa.UniqueConstraint("account_id", "month", name="uq_ebay_ad_month"),
    )
    op.create_table(
        "ebay_ad_spend",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False, index=True),
        sa.Column("month", sa.Date(), nullable=False, index=True),
        sa.Column("funding_model", sa.String(30), nullable=False),
        sa.Column("campaign_ref", sa.String(100)),
        sa.Column("listing_ref", sa.String(100), index=True),
        sa.Column("transaction_ref", sa.String(100)),
        sa.Column("sale_type", sa.String(40)),
        sa.Column("ad_fee", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("sale_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("clicks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("impressions", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "ebay_api_calls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("api", sa.String(30), nullable=False),
        sa.Column("called_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), index=True),
    )


def downgrade():
    op.drop_table("ebay_api_calls")
    op.drop_table("ebay_ad_spend")
    op.drop_table("ebay_ad_months")
    op.drop_table("ebay_ad_campaigns")
