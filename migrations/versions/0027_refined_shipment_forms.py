"""Persist fee units, legacy billing basis and optional individual carton tracking.

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    for name, type_ in {
        "pickup_required": sa.Boolean(), "pickup_fee_type": sa.String(10),
        "pickup_fee_value": sa.Numeric(14, 4), "platform_fee_base": sa.String(20),
    }.items():
        op.add_column("shipments", sa.Column(name, type_, nullable=True))
    op.add_column("shipment_legs", sa.Column("chargeable_basis", sa.String(12), nullable=True))
    op.add_column("shipment_tracking", sa.Column("carton_number", sa.Integer(), nullable=True))
    with op.batch_alter_table("shipment_tracking") as batch:
        batch.create_unique_constraint("uq_tracking_leg_carton", ["leg_id", "carton_number"])
        batch.create_check_constraint("tracking_carton_positive", "carton_number IS NULL OR carton_number > 0")


def downgrade():
    with op.batch_alter_table("shipment_tracking") as batch:
        batch.drop_constraint("tracking_carton_positive", type_="check")
        batch.drop_constraint("uq_tracking_leg_carton", type_="unique")
        batch.drop_column("carton_number")
    op.drop_column("shipment_legs", "chargeable_basis")
    for name in ("platform_fee_base", "pickup_fee_value", "pickup_fee_type", "pickup_required"):
        op.drop_column("shipments", name)
