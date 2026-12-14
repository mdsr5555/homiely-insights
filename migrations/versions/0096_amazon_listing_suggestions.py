"""Listing Health's "Suggest with Claude": each suggestion, with its tokens and cost for the monthly
cap. No buyer data.

Revision ID: 0096
Revises: 0095
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_listing_suggestions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("seller_sku", sa.String(200), nullable=False),
        sa.Column("asked_by", sa.String(200)),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error", sa.String(300)),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(10, 5), nullable=False, server_default="0"),
        sa.Column("result", sa.Text()),
    )
    op.create_index("ix_amazon_listing_suggestions_sku", "amazon_listing_suggestions", ["marketplace", "seller_sku"])


def downgrade():
    op.drop_index("ix_amazon_listing_suggestions_sku", table_name="amazon_listing_suggestions")
    op.drop_table("amazon_listing_suggestions")
