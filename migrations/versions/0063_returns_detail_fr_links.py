"""Returns: each return's Amazon order ID, fulfilment centre and licence plate number (not
personal: no buyer details are kept), filled in as the returns sync reads each period again.
Amazon France: linked Amazon listings recorded under the UK (or without a marketplace) that
clearly belong to Amazon France move under it (services/fr_links.py); uncertain ones are listed,
not moved. Downgrade drops the columns; moved links stay under Amazon France.

Revision ID: 0063
Revises: 0062
Create Date: 2026-10-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade():
    from app.services import fr_links

    op.add_column("amazon_returns", sa.Column("order_id", sa.String(40), nullable=True))
    op.add_column("amazon_returns", sa.Column("fulfillment_center", sa.String(20), nullable=True))
    op.add_column("amazon_returns", sa.Column("license_plate", sa.String(40), nullable=True))
    for line in fr_links.move(op.get_bind()).lines():
        print(line)


def downgrade():
    with op.batch_alter_table("amazon_returns") as batch:
        batch.drop_column("license_plate")
        batch.drop_column("fulfillment_center")
        batch.drop_column("order_id")
