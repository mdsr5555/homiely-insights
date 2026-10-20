"""One store for eBay links: move the product page's catalogue eBay links into the eBay links
(ebay_product_mappings), without losing any (app/services/ebay_links.py). Prints the counts
before and after, and lists conflicts and links waiting for an eBay sync (both kept).

Revision ID: 0045
Revises: 0044
Create Date: 2026-10-14
"""
from alembic import op
from sqlalchemy.orm import Session

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None
DOWNGRADE_NOOP = ("Data only: the previous version reads the eBay links too, and each moved catalogue link "
                  "keeps its history (product_mapping_history, action ebay_link_moved).")


def upgrade():
    from app.services import ebay_links

    from app.migration_support import schema_tolerant
    db = schema_tolerant(Session(bind=op.get_bind()))  # only the columns this database has yet
    report = ebay_links.consolidate(db, apply=True)
    db.flush()
    for line in report.lines():
        print(line)


def downgrade():
    pass  # see DOWNGRADE_NOOP
