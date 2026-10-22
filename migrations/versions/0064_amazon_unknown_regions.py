"""Amazon listings recorded without a marketplace (UNKNOWN, old merged data) get the marketplace
their SKU has sales, stock or returns in when it's only one (UK or France); the rest are listed
here to assign by hand (Products -> Amazon products, Marketplace unknown). Data only: nothing to
undo on downgrade (assigned ones keep their marketplace).

Revision ID: 0064
Revises: 0063
Create Date: 2026-10-22
"""
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None
DOWNGRADE_NOOP = "Data only: listings given their marketplace keep it (nothing to undo)."


def upgrade():
    from app.services import fr_links

    for line in fr_links.resolve_unknown(op.get_bind()).lines():
        print(line)


def downgrade():
    pass
