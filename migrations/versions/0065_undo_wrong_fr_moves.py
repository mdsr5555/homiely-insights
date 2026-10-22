"""Amazon France links: migration 0063 read "FRF" in a SKU as France, but it's a product code
(FBM-FRF-BLK-01-UK is a UK listing). Links it moved by that name alone, with no France sales,
stock or returns of their own, go back where they were; the rule is corrected
(services/fr_links.france_name). Data only.

Revision ID: 0065
Revises: 0064
Create Date: 2026-10-22
"""
from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None
DOWNGRADE_NOOP = "Data only: links put back under the UK stay there (they were never France's)."


def upgrade():
    from app.services import fr_links

    found = fr_links.undo_wrong_moves(op.get_bind())
    print(f"Amazon France links moved by mistake: {len(found)} put back" + (":" if found else "."))
    for line in found:
        print(f"  {line}")


def downgrade():
    pass
