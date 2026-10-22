"""Lists remember each person's page size (25 / 50 / 100); a master product can have an uploaded
picture (super admin) shown instead of the Amazon / eBay one; eBay listings keep their gallery
picture (the fallback when a product has no Amazon picture). Only adds columns.

Revision ID: 0053
Revises: 0052
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("page_size", sa.Integer(), nullable=True))
    op.add_column("product_variants", sa.Column("image_override", sa.String(200), nullable=True))
    op.add_column("ebay_listings", sa.Column("image_url", sa.String(500), nullable=True))


def downgrade():
    op.drop_column("ebay_listings", "image_url")
    op.drop_column("product_variants", "image_override")
    op.drop_column("users", "page_size")
