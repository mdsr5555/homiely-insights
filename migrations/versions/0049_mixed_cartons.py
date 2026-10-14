"""Mixed cartons: a carton type can hold several SKUs (shipment_carton_items: SKU and units in
each carton); for those the type's own SKU and units per carton are empty.

Revision ID: 0049
Revises: 0048
Create Date: 2026-10-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None
DOWNGRADE_GUARD_REASON = "Saved mixed cartons need shipment_carton_items: restore the pre-upgrade backup to go back."


def upgrade():
    op.create_table(
        "shipment_carton_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("carton_type_id", sa.Integer(), sa.ForeignKey("shipment_carton_types.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.CheckConstraint("units > 0", name="carton_item_units_positive"),
    )
    op.create_index("ix_shipment_carton_items_carton_type_id", "shipment_carton_items", ["carton_type_id"])
    op.alter_column("shipment_carton_types", "sku_id", existing_type=sa.Integer(), nullable=True)
    op.alter_column("shipment_carton_types", "units_per_carton", existing_type=sa.Integer(), nullable=True)
    op.drop_constraint("carton_type_units_positive", "shipment_carton_types", type_="check")
    op.create_check_constraint("carton_type_units_positive", "shipment_carton_types", "units_per_carton IS NULL OR units_per_carton > 0")


def downgrade():
    # Only possible while no mixed cartons are saved (they need the items).
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM shipment_carton_items")):
        raise RuntimeError("Mixed cartons are saved: restore the pre-upgrade backup to go back.")
    op.drop_constraint("carton_type_units_positive", "shipment_carton_types", type_="check")
    op.create_check_constraint("carton_type_units_positive", "shipment_carton_types", "units_per_carton > 0")
    op.alter_column("shipment_carton_types", "units_per_carton", existing_type=sa.Integer(), nullable=False)
    op.alter_column("shipment_carton_types", "sku_id", existing_type=sa.Integer(), nullable=False)
    op.drop_index("ix_shipment_carton_items_carton_type_id", table_name="shipment_carton_items")
    op.drop_table("shipment_carton_items")
