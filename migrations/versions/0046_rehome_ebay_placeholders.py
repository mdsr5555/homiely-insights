"""eBay sales on a placeholder variation whose SKU is one listing variation's SKU move to that
variation (eBay gave the variation a new variation ID, so the order didn't match it).

Revision ID: 0046
Revises: 0045
Create Date: 2026-10-14
"""
from alembic import op
from sqlalchemy.orm import Session

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None
DOWNGRADE_NOOP = ("Data only: lines moved to the listing variation the same SKU names; the previous version reads "
                  "them there too, and each moved link keeps its history (action ebay_link_moved).")


def upgrade():
    from app.services import ebay

    from app.migration_support import schema_tolerant
    db = schema_tolerant(Session(bind=op.get_bind()))  # only the columns this database has yet
    report = ebay.rehome_placeholders(db)
    db.flush()
    print(f"eBay sales on placeholders moved to their listing variation (same SKU): {len(report)} placeholder(s)")
    for line in report:
        print("  " + line)


def downgrade():
    pass  # see DOWNGRADE_NOOP
