"""Shipments → Amazon shipments: whether a shipment goes with Amazon's partnered carrier (its
tracking stays with Amazon: the API has no box tracking IDs for it).

Revision ID: 0082
Revises: 0081
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("amazon_fba_shipments", sa.Column("carrier_partnered", sa.Boolean(), nullable=True))


def downgrade():
    op.drop_column("amazon_fba_shipments", "carrier_partnered")
