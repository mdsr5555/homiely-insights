"""Listing status, parent ASINs, and automatic products.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-02
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("skus", sa.Column("listing_status", sa.String(20)))
    op.add_column("skus", sa.Column("parent_asin", sa.String(20)))
    op.add_column(
        "skus", sa.Column("is_parent", sa.Boolean(), nullable=False, server_default="false")
    )
    op.add_column("skus", sa.Column("catalog_checked_at", sa.DateTime(timezone=True)))

    op.add_column("products", sa.Column("source_asin", sa.String(20)))
    op.create_unique_constraint("products_source_asin_key", "products", ["source_asin"])
    op.add_column("products", sa.Column("merged_into_id", sa.Integer()))
    op.create_foreign_key(
        "products_merged_into_id_fkey", "products", "products", ["merged_into_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("products_merged_into_id_fkey", "products", type_="foreignkey")
    op.drop_column("products", "merged_into_id")
    op.drop_constraint("products_source_asin_key", "products", type_="unique")
    op.drop_column("products", "source_asin")

    op.drop_column("skus", "catalog_checked_at")
    op.drop_column("skus", "is_parent")
    op.drop_column("skus", "parent_asin")
    op.drop_column("skus", "listing_status")
