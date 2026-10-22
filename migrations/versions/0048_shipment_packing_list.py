"""Shipments' packing list: carton types (SKU, size, gross weight, cartons, units per carton) and
each destination's contents (cartons of a type). Existing shipments are converted from their
carton groups with every total unchanged where that can be told without guessing (one SKU and
one carton size per destination, units dividing evenly); the others are listed, unchanged.

Revision ID: 0048
Revises: 0047
Create Date: 2026-10-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "shipment_carton_types",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("length_cm", sa.Numeric(7, 1), nullable=False),
        sa.Column("width_cm", sa.Numeric(7, 1), nullable=False),
        sa.Column("height_cm", sa.Numeric(7, 1), nullable=False),
        sa.Column("weight_kg", sa.Numeric(8, 2), nullable=False),
        sa.Column("cartons", sa.Integer(), nullable=False),
        sa.Column("units_per_carton", sa.Integer(), nullable=False),
        sa.CheckConstraint("cartons > 0", name="carton_type_cartons_positive"),
        sa.CheckConstraint("units_per_carton > 0", name="carton_type_units_positive"),
    )
    op.create_index("ix_shipment_carton_types_shipment", "shipment_carton_types", ["shipment_id"])
    op.create_table(
        "shipment_leg_contents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("leg_id", sa.Integer(), sa.ForeignKey("shipment_legs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("carton_type_id", sa.Integer(), sa.ForeignKey("shipment_carton_types.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cartons", sa.Integer(), nullable=False),
        sa.CheckConstraint("cartons > 0", name="leg_content_cartons_positive"),
    )
    op.create_index("ix_shipment_leg_contents_leg_id", "shipment_leg_contents", ["leg_id"])
    op.create_index("ix_shipment_leg_contents_carton_type_id", "shipment_leg_contents", ["carton_type_id"])

    from app.services import packing
    from app.migration_support import schema_tolerant
    db = schema_tolerant(Session(bind=op.get_bind()))  # only the columns this database has yet
    for line in packing.convert_all(db):
        print(line)
    db.flush()


def downgrade():
    op.drop_index("ix_shipment_leg_contents_carton_type_id", table_name="shipment_leg_contents")
    op.drop_index("ix_shipment_leg_contents_leg_id", table_name="shipment_leg_contents")
    op.drop_table("shipment_leg_contents")
    op.drop_index("ix_shipment_carton_types_shipment", table_name="shipment_carton_types")
    op.drop_table("shipment_carton_types")
