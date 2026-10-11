"""Optional freight costs, Amazon reference and editable draft terms.

Revision ID: 0026
Revises: 0025
"""
import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

SHIPMENT = {
    "origin_address": sa.Text(), "payment_terms": sa.Text(), "freight_terms": sa.Text(),
    "pickup_fee": sa.Numeric(14, 2), "platform_fee_type": sa.String(10),
    "platform_fee_value": sa.Numeric(14, 4),
}
LEG = {
    "amazon_reference_id": sa.String(1024), "forwarder_id": sa.Integer(),
    "shipping_method": sa.String(10), "volumetric_divisor": sa.Numeric(14, 3),
    "agreed_chargeable_weight": sa.Numeric(14, 3), "rate_per_kg": sa.Numeric(14, 4),
    "shipping_cost": sa.Numeric(14, 2),
}


def upgrade():
    op.add_column("amazon_inbound_shipments", sa.Column("api_shipment_id", sa.String(80), nullable=True))
    op.add_column("amazon_inbound_shipments", sa.Column("amazon_reference_id", sa.String(1024), nullable=True))
    for name, type_ in SHIPMENT.items():
        op.add_column("shipments", sa.Column(name, type_, nullable=True))
    for name, type_ in LEG.items():
        op.add_column("shipment_legs", sa.Column(name, type_, nullable=True))
    with op.batch_alter_table("shipment_legs") as batch:
        batch.create_foreign_key("fk_leg_forwarder", "suppliers", ["forwarder_id"], ["id"])
        batch.drop_constraint("leg_destination_valid", type_="check")
        batch.create_check_constraint("leg_destination_valid", "destination IN ('amazon_uk', 'amazon_fr', 'private_uk', 'other')")


def downgrade():
    op.drop_column("amazon_inbound_shipments", "amazon_reference_id")
    op.drop_column("amazon_inbound_shipments", "api_shipment_id")
    with op.batch_alter_table("shipment_legs") as batch:
        batch.drop_constraint("fk_leg_forwarder", type_="foreignkey")
        batch.drop_constraint("leg_destination_valid", type_="check")
        batch.create_check_constraint("leg_destination_valid", "destination IN ('amazon_uk', 'amazon_fr', 'private_uk')")
        for name in reversed(LEG):
            batch.drop_column(name)
    for name in reversed(SHIPMENT):
        op.drop_column("shipments", name)
