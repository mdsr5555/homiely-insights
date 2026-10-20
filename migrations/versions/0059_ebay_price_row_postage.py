"""eBay Monthly report: postage changed for one price row (a master product's orders at one
selling price, in one month). Only adds.

Revision ID: 0059
Revises: 0058
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ebay_price_postage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product_variants.id"), nullable=False, index=True),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),  # the price paid per unit, incl. VAT
        sa.Column("rate_key", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(320), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "month", "price", name="uq_ebay_price_postage"),
    )


def downgrade():
    op.drop_table("ebay_price_postage")
