"""DDP orders: carton details, as on shipments. The order's packing list (carton types: one SKU
or a mix, size, gross weight, cartons, units per carton) and each delivery destination's
contents (cartons of a type). Optional: carton details can come later (until then the landed
cost says it's incomplete). Only adds.

Revision ID: 0062
Revises: 0061
Create Date: 2026-10-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ddp_carton_types",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=True),
        sa.Column("length_cm", sa.Numeric(7, 1), nullable=False),
        sa.Column("width_cm", sa.Numeric(7, 1), nullable=False),
        sa.Column("height_cm", sa.Numeric(7, 1), nullable=False),
        sa.Column("weight_kg", sa.Numeric(8, 2), nullable=False),
        sa.Column("cartons", sa.Integer(), nullable=False),
        sa.Column("units_per_carton", sa.Integer(), nullable=True),
        sa.CheckConstraint("cartons > 0", name="ddp_carton_type_cartons_positive"),
        sa.CheckConstraint("units_per_carton IS NULL OR units_per_carton > 0", name="ddp_carton_type_units_positive"),
    )
    op.create_index("ix_ddp_carton_types_order", "ddp_carton_types", ["order_id"])
    op.create_table(
        "ddp_carton_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("carton_type_id", sa.Integer(), sa.ForeignKey("ddp_carton_types.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.CheckConstraint("units > 0", name="ddp_carton_item_units_positive"),
    )
    op.create_table(
        "ddp_destination_contents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("destination_id", sa.Integer(), sa.ForeignKey("ddp_destinations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("carton_type_id", sa.Integer(), sa.ForeignKey("ddp_carton_types.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cartons", sa.Integer(), nullable=False),
        sa.CheckConstraint("cartons > 0", name="ddp_content_cartons_positive"),
    )


def downgrade():
    op.drop_table("ddp_destination_contents")
    op.drop_table("ddp_carton_items")
    op.drop_index("ix_ddp_carton_types_order", table_name="ddp_carton_types")
    op.drop_table("ddp_carton_types")
