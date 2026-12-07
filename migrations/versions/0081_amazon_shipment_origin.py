"""Shipments → Amazon shipments: where each shipment is sent from (Amazon's ship-from country
and town: our forwarder in China or our own UK warehouse, never a customer), for the route
(China → UK, UK → UK).

Revision ID: 0081
Revises: 0080
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("amazon_fba_shipments", sa.Column("ship_from_country", sa.String(2), nullable=True))
    op.add_column("amazon_fba_shipments", sa.Column("ship_from_city", sa.String(100), nullable=True))


def downgrade():
    op.drop_column("amazon_fba_shipments", "ship_from_city")
    op.drop_column("amazon_fba_shipments", "ship_from_country")
