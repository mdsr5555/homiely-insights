"""eBay returns: item not received cases (Post-Order inquiries) kept with the returns: what kind
each row is, and what the buyer claimed (eBay gives no refund amount for a case; the page shows
the refunds eBay booked on its order). Never the buyer.

Revision ID: 0076
Revises: 0075
Create Date: 2026-11-18
"""
import sqlalchemy as sa
from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ebay_returns", sa.Column("kind", sa.String(20), nullable=False, server_default="return"))
    op.add_column("ebay_returns", sa.Column("claim_amount", sa.Numeric(12, 2), nullable=True))


def downgrade():
    with op.batch_alter_table("ebay_returns") as batch:
        batch.drop_column("claim_amount")
        batch.drop_column("kind")
