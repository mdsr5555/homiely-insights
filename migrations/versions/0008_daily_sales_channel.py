"""Sales channel on daily_sales (amazon / ebay / tiktok). Existing rows are Amazon.

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-05
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "daily_sales",
        sa.Column("channel", sa.String(10), nullable=False, server_default="amazon"),
    )
    op.create_check_constraint("channel_valid", "daily_sales", "channel IN ('amazon', 'ebay', 'tiktok')")
    # One row per SKU, channel, marketplace and day (was: per SKU, marketplace and day).
    op.drop_constraint("uq_daily_sales_sku_mkt_date", "daily_sales", type_="unique")
    op.create_unique_constraint(
        "uq_daily_sales_sku_channel_mkt_date", "daily_sales", ["sku_id", "channel", "marketplace", "date"]
    )


def downgrade() -> None:
    op.execute("DELETE FROM daily_sales WHERE channel <> 'amazon'")
    op.drop_constraint("uq_daily_sales_sku_channel_mkt_date", "daily_sales", type_="unique")
    op.create_unique_constraint(
        "uq_daily_sales_sku_mkt_date", "daily_sales", ["sku_id", "marketplace", "date"]
    )
    op.drop_constraint("channel_valid", "daily_sales", type_="check")
    op.drop_column("daily_sales", "channel")
