"""eBay listings can be marked Not tracked (discontinued or eBay-only, never linked to a product):
a new mapping status. Their sales stay stored but are left out of product figures.

Revision ID: 0043
Revises: 0042
Create Date: 2026-10-11
"""
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

NEW = "(status='confirmed' AND product_id IS NOT NULL) OR (status IN ('unmapped','not_tracked') AND product_id IS NULL)"
OLD = "(status='confirmed' AND product_id IS NOT NULL) OR (status='unmapped' AND product_id IS NULL)"


def upgrade():
    op.drop_constraint("ebay_mapping_consistent", "ebay_product_mappings", type_="check")
    op.create_check_constraint("ebay_mapping_consistent", "ebay_product_mappings", NEW)


def downgrade():
    # The old schema has no Not tracked: those listings become plain unlinked ones again.
    op.execute("UPDATE ebay_product_mappings SET status = 'unmapped' WHERE status = 'not_tracked'")
    op.drop_constraint("ebay_mapping_consistent", "ebay_product_mappings", type_="check")
    op.create_check_constraint("ebay_mapping_consistent", "ebay_product_mappings", OLD)
