"""Ranking: each ASIN's Amazon Best Sellers Rank by day (main category and sub-categories), read
daily from the Catalog Items API. No buyer data.

Revision ID: 0094
Revises: 0093
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_ranks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("asin", sa.String(20), nullable=False),
        sa.Column("main", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("category_id", sa.String(100), nullable=False),
        sa.Column("category", sa.String(300), nullable=False),
        sa.Column("link", sa.String(500)),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("snapshot_date", "marketplace", "asin", "category_id", name="uq_amazon_ranks"),
    )
    op.create_index("ix_amazon_ranks_day", "amazon_ranks", ["marketplace", "snapshot_date"])
    op.create_index("ix_amazon_ranks_asin", "amazon_ranks", ["marketplace", "asin", "snapshot_date"])


def downgrade():
    op.drop_index("ix_amazon_ranks_asin", table_name="amazon_ranks")
    op.drop_index("ix_amazon_ranks_day", table_name="amazon_ranks")
    op.drop_table("amazon_ranks")
