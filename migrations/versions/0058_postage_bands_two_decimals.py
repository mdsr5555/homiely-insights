"""eBay postage worked out per order from weight: each postage rate gets a minimum weight (its
band is min <= weight < max); a product's postage override can say "back to automatic" (no
rate). Master products' weights and sizes are kept to 2 decimals (1.99 kg, 23.50 cm): the stored
values are rounded and the columns hold 2 decimals from now on.

Revision ID: 0058
Revises: 0057
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None

MEASURES = ("weight", "length", "width", "height", "packaging_weight", "packaging_length", "packaging_width", "packaging_height")


def upgrade():
    op.add_column("ebay_postage_rates", sa.Column("min_weight_kg", sa.Numeric(8, 3), nullable=True))
    with op.batch_alter_table("ebay_product_postage") as batch:
        batch.alter_column("rate_key", existing_type=sa.Integer(), nullable=True)
    for column in MEASURES:
        op.execute(f"UPDATE product_variants SET {column} = ROUND({column}, 2) WHERE {column} IS NOT NULL")
    with op.batch_alter_table("product_variants") as batch:
        for column in MEASURES:
            batch.alter_column(column, existing_type=sa.Numeric(14, 4), type_=sa.Numeric(14, 2), existing_nullable=True)


def downgrade():
    with op.batch_alter_table("product_variants") as batch:
        for column in MEASURES:
            batch.alter_column(column, existing_type=sa.Numeric(14, 2), type_=sa.Numeric(14, 4), existing_nullable=True)
    op.execute("DELETE FROM ebay_product_postage WHERE rate_key IS NULL")
    with op.batch_alter_table("ebay_product_postage") as batch:
        batch.alter_column("rate_key", existing_type=sa.Integer(), nullable=False)
    op.drop_column("ebay_postage_rates", "min_weight_kg")
