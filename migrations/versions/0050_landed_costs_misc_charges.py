"""Landed unit costs and miscellaneous charges: each shipment destination's misc charges
(amount, description), a USD -> GBP rate per shipment, the card fee % and the "use landed costs
in Profit & Loss" option.

Revision ID: 0050
Revises: 0049
Create Date: 2026-10-15
"""
import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("shipment_legs", sa.Column("misc_amount", sa.Numeric(14, 2), nullable=True))
    op.add_column("shipment_legs", sa.Column("misc_description", sa.String(200), nullable=True))
    op.add_column("shipments", sa.Column("usd_to_gbp", sa.Numeric(12, 6), nullable=True))
    op.add_column("company_profile", sa.Column("card_fee_percent", sa.Numeric(5, 2), nullable=False, server_default="3"))
    op.add_column("company_profile", sa.Column("landed_costs_in_pnl", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("company_profile", "landed_costs_in_pnl")
    op.drop_column("company_profile", "card_fee_percent")
    op.drop_column("shipments", "usd_to_gbp")
    op.drop_column("shipment_legs", "misc_description")
    op.drop_column("shipment_legs", "misc_amount")
