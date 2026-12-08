"""Amazon Ads: the reports asked of Amazon, remembered and collected by a later run once ready
(Amazon can take hours to make one), instead of waiting for them or asking again.

Revision ID: 0086
Revises: 0085
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_ads_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("amazon_ads_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ad_product", sa.String(2), nullable=False),
        sa.Column("start", sa.Date(), nullable=False),
        sa.Column("end", sa.Date(), nullable=False),
        sa.Column("report_id", sa.String(100), nullable=False),
        sa.Column("batch", sa.String(40), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("rows", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.CheckConstraint("status IN ('pending','done','failed')", name="amazon_ads_report_status_valid"),
    )
    op.create_index("ix_amazon_ads_reports_status", "amazon_ads_reports", ["status"])


def downgrade():
    op.drop_index("ix_amazon_ads_reports_status", table_name="amazon_ads_reports")
    op.drop_table("amazon_ads_reports")
