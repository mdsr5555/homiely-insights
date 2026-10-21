"""DDP Supplier Agreement details: on DDP orders, the importer of record (the Supplier, its
freight forwarder or us, the Buyer, with our EORI number), the transport mode and the vessel /
flight (the shipping date is the existing DDP dispatch date); each DDP delivery destination's
ETA; and our EORI number on the Company profile. Only adds empty columns: existing orders and
agreements don't change.

Revision ID: 0066
Revises: 0065
Create Date: 2026-10-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("purchase_orders", sa.Column("importer_of_record", sa.String(12), nullable=True))
    op.add_column("purchase_orders", sa.Column("ddp_transport_mode", sa.String(10), nullable=True))
    op.add_column("purchase_orders", sa.Column("ddp_vessel", sa.String(100), nullable=True))
    op.add_column("ddp_destinations", sa.Column("eta", sa.Date(), nullable=True))
    op.add_column("company_profile", sa.Column("eori_number", sa.String(30), nullable=True))


def downgrade():
    with op.batch_alter_table("company_profile") as batch:
        batch.drop_column("eori_number")
    with op.batch_alter_table("ddp_destinations") as batch:
        batch.drop_column("eta")
    with op.batch_alter_table("purchase_orders") as batch:
        batch.drop_column("ddp_vessel")
        batch.drop_column("ddp_transport_mode")
        batch.drop_column("importer_of_record")
