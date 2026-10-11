"""Amazon customer returns (FBA and FBM), for the Returns tab and SKU pages.

Revision ID: 0022
Revises: 0021
Create Date: 2026-10-08
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "amazon_returns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("channel", sa.String(3), nullable=False),
        sa.Column("return_date", sa.Date(), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="SET NULL")),
        sa.Column("seller_sku", sa.String(100), nullable=False),
        sa.Column("asin", sa.String(20)),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("reason", sa.String(200)),
        sa.Column("disposition", sa.String(40)),
        sa.Column("status", sa.String(100)),
        sa.Column("comment", sa.Text()),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("marketplace IN ('UK', 'FR')", name="return_marketplace_valid"),
        sa.CheckConstraint("channel IN ('fba', 'fbm')", name="return_channel_valid"),
    )
    op.create_index("ix_amazon_returns_date", "amazon_returns", ["marketplace", "return_date"])
    op.create_index("ix_amazon_returns_sku", "amazon_returns", ["sku_id"])


def downgrade() -> None:
    op.drop_index("ix_amazon_returns_sku", "amazon_returns")
    op.drop_index("ix_amazon_returns_date", "amazon_returns")
    op.drop_table("amazon_returns")
