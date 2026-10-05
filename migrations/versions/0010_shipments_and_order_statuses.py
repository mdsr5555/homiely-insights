"""Shipments (with lines, tracking numbers and history), simpler order statuses.

Order statuses become Draft / In production / Shipped / Completed / Cancelled:
Confirmed, Ready and Partly shipped -> In production; Closed -> Completed. The status
history keeps its old entries as they were.

The v0.1 `shipments` and `shipment_lines` tables were never used by the app, so they are
replaced. `storage_movements` gets a link to the shipment that delivered the units.

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-05
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_ORDER_STATUSES = "'draft', 'confirmed', 'in_production', 'ready', 'partly_shipped', 'shipped', 'closed', 'cancelled'"
ORDER_STATUSES = "'draft', 'in_production', 'shipped', 'completed', 'cancelled'"
SHIPMENT_STATUSES = "'booked', 'in_transit', 'delivered', 'received', 'cancelled'"
DESTINATIONS = "'amazon_uk', 'amazon_fr', 'private_uk'"
MODES = "'sea', 'air', 'rail', 'truck'"
COURIERS = "'dpd', 'ups', 'dhl', 'fedex', 'royal_mail', 'evri', 'other'"

# Old order status -> new one (statuses not listed stay as they are).
STATUS_MAP = {
    "confirmed": "in_production",
    "ready": "in_production",
    "partly_shipped": "in_production",
    "closed": "completed",
}


def status_updates() -> list[str]:
    """The UPDATE statements that move orders to the new statuses (tested in test_shipments.py)."""
    return [
        f"UPDATE purchase_orders SET status = '{new}' WHERE status = '{old}'"
        for old, new in STATUS_MAP.items()
    ]


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    # ---- order statuses
    op.drop_constraint("status_valid", "purchase_orders", type_="check")
    for statement in status_updates():
        op.execute(statement)
    op.create_check_constraint("status_valid", "purchase_orders", f"status IN ({ORDER_STATUSES})")

    # ---- shipments (replacing the unused v0.1 tables)
    op.drop_table("shipment_lines")
    op.drop_table("shipments")

    op.create_table(
        "shipments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_number", sa.String(20), nullable=False, unique=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id"), nullable=False),
        sa.Column("forwarder_id", sa.Integer(), sa.ForeignKey("suppliers.id")),
        sa.Column("forwarder_ref", sa.String(100)),
        sa.Column("destination", sa.String(12), nullable=False),
        sa.Column("cartons", sa.Integer()),
        sa.Column("carton_length_cm", sa.Numeric(7, 1)),
        sa.Column("carton_width_cm", sa.Numeric(7, 1)),
        sa.Column("carton_height_cm", sa.Numeric(7, 1)),
        sa.Column("weight_kg", sa.Numeric(10, 2)),
        sa.Column("transport_mode", sa.String(10)),
        sa.Column("vessel", sa.String(200)),
        sa.Column("voyage", sa.String(100)),
        sa.Column("dispatch_date", sa.Date()),
        sa.Column("eta", sa.Date()),
        sa.Column("courier", sa.String(20)),
        sa.Column("fba_shipment_id", sa.String(20)),
        sa.Column("notes", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False, server_default="booked"),
        sa.Column("amazon_status", sa.String(30)),
        sa.Column("amazon_checked_at", sa.DateTime(timezone=True)),
        sa.Column("received_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(f"status IN ({SHIPMENT_STATUSES})", name="status_valid"),
        sa.CheckConstraint(f"destination IN ({DESTINATIONS})", name="destination_valid"),
        sa.CheckConstraint(f"transport_mode IS NULL OR transport_mode IN ({MODES})", name="mode_valid"),
        sa.CheckConstraint(f"courier IS NULL OR courier IN ({COURIERS})", name="courier_valid"),
        sa.CheckConstraint("eta IS NULL OR dispatch_date IS NULL OR eta >= dispatch_date", name="eta_after_dispatch"),
        sa.UniqueConstraint("year", "seq", name="uq_shipments_year_seq"),
    )
    op.create_index("ix_shipments_order", "shipments", ["order_id"])

    op.create_table(
        "shipment_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("received_units", sa.Integer()),
        sa.CheckConstraint("units > 0", name="units_positive"),
        sa.CheckConstraint("received_units IS NULL OR received_units >= 0", name="received_not_negative"),
    )
    op.create_index("ix_shipment_lines_sku", "shipment_lines", ["sku_id"])

    op.create_table(
        "shipment_tracking",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("number", sa.String(60), nullable=False),
    )
    op.create_index("ix_shipment_tracking_number", "shipment_tracking", ["number"])

    op.create_table(
        "shipment_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("user_name", sa.String(200)),
        _created_at(),
    )

    op.add_column(
        "storage_movements",
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="SET NULL")),
    )


def downgrade() -> None:
    op.drop_column("storage_movements", "shipment_id")
    op.drop_table("shipment_history")
    op.drop_index("ix_shipment_tracking_number", "shipment_tracking")
    op.drop_table("shipment_tracking")
    op.drop_index("ix_shipment_lines_sku", "shipment_lines")
    op.drop_table("shipment_lines")
    op.drop_index("ix_shipments_order", "shipments")
    op.drop_table("shipments")

    # The v0.1 tables, as migration 0001 made them.
    op.create_table(
        "shipments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference", sa.String(100), nullable=False),
        sa.Column("supplier", sa.String(200)),
        sa.Column("ship_date", sa.Date()),
        sa.Column("eta", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
        sa.Column("notes", sa.Text()),
        _created_at(),
        sa.CheckConstraint("status IN ('planned', 'in_transit', 'arrived', 'cancelled')", name="status_valid"),
    )
    op.create_table(
        "shipment_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("destination", sa.String(10), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.CheckConstraint("destination IN ('UK_FBA', 'FR_FBA', 'STORAGE')", name="destination_valid"),
    )

    op.drop_constraint("status_valid", "purchase_orders", type_="check")
    op.execute("UPDATE purchase_orders SET status = 'closed' WHERE status = 'completed'")
    op.create_check_constraint("status_valid", "purchase_orders", f"status IN ({OLD_ORDER_STATUSES})")
