"""Amazon links recorded twice, without a marketplace (UNKNOWN: the first catalogue migration,
"add a listing from an inventory SKU", "Ignore") and under their marketplace (UK, from the
listings sync), become one: the marketplace's link keeps (or takes over) the product mapping,
the history moves to it, and the no-marketplace row goes. Two rows linked to different products
are kept and listed. Prints what it did (app/services/catalogue.merge_unknown_amazon_links).

Revision ID: 0051
Revises: 0050
Create Date: 2026-10-16
"""
from alembic import op
from sqlalchemy.orm import Session

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None
DOWNGRADE_NOOP = ("Data only: the previous version reads the one marketplace link the same way (it kept a "
                  "no-marketplace twin only by accident), and each merge is in the history (action listing_merged).")


def upgrade():
    from app.services.catalogue import merge_unknown_amazon_links

    from app.migration_support import schema_tolerant
    db = schema_tolerant(Session(bind=op.get_bind()))  # only the columns this database has yet
    report = merge_unknown_amazon_links(db)
    db.flush()
    for line in report.lines():
        print(line)


def downgrade():
    pass  # see DOWNGRADE_NOOP
