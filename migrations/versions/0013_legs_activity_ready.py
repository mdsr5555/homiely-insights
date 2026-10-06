"""Ready for shipment, the activity log, DDP addresses, label notes, shipment legs.

- Order status Shipped becomes Ready for shipment.
- One activity log (`activities`) replaces purchase_order_history and shipment_history;
  their entries are copied in (Shipped renamed there too).
- Orders get DDP delivery addresses (per destination) and label notes.
- Shipments get destination legs (`shipment_legs`) with their own address, FBA shipment ID,
  courier, ETA, status, carton groups (`shipment_carton_groups`), contents and tracking.
  Every existing shipment becomes one leg; its cartons become one carton group.

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-06
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = "'finding_supplier', 'in_production', 'shipped', 'completed', 'cancelled'"
STATUSES = "'finding_supplier', 'in_production', 'ready_for_shipment', 'completed', 'cancelled'"
LEG_STATUSES = "'booked', 'in_transit', 'delivered', 'received'"
DESTINATIONS = "'amazon_uk', 'amazon_fr', 'private_uk'"
COURIERS = "'dpd', 'ups', 'dhl', 'fedex', 'royal_mail', 'evri', 'other'"

# Old order status -> new one.
STATUS_MAP = {"shipped": "ready_for_shipment"}


def status_updates() -> list[str]:
    """The UPDATE statements that rename order statuses (tested in test_legs_activity.py)."""
    statements = []
    for old, new in STATUS_MAP.items():
        statements.append(f"UPDATE purchase_orders SET status = '{new}' WHERE status = '{old}'")
    return statements


def activity_status_updates() -> list[str]:
    """The same rename for order status entries in the activity log."""
    statements = []
    for old, new in STATUS_MAP.items():
        for column in ("from_status", "to_status"):
            statements.append(
                f"UPDATE activities SET {column} = '{new}' WHERE {column} = '{old}' AND shipment_id IS NULL"
            )
    return statements


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    # ---- orders
    op.drop_constraint("status_valid", "purchase_orders", type_="check")
    for statement in status_updates():
        op.execute(statement)
    op.create_check_constraint("status_valid", "purchase_orders", f"status IN ({STATUSES})")
    for column in ("ddp_address_amazon_uk", "ddp_address_amazon_fr", "ddp_address_private_uk", "label_notes"):
        op.add_column("purchase_orders", sa.Column(column, sa.Text()))

    # ---- shipment legs (created before activities, which point at shipments too)
    op.create_table(
        "shipment_legs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("destination", sa.String(12), nullable=False),
        sa.Column("address", sa.Text()),
        sa.Column("fc_code", sa.String(10)),
        sa.Column("fba_shipment_id", sa.String(20)),
        sa.Column("amazon_status", sa.String(30)),
        sa.Column("amazon_checked_at", sa.DateTime(timezone=True)),
        sa.Column("courier", sa.String(20)),
        sa.Column("eta", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False, server_default="booked"),
        sa.Column("received_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"status IN ({LEG_STATUSES})", name="leg_status_valid"),
        sa.CheckConstraint(f"destination IN ({DESTINATIONS})", name="leg_destination_valid"),
        sa.CheckConstraint(f"courier IS NULL OR courier IN ({COURIERS})", name="leg_courier_valid"),
    )
    op.create_index("ix_shipment_legs_shipment", "shipment_legs", ["shipment_id"])
    op.create_table(
        "shipment_carton_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("leg_id", sa.Integer(), sa.ForeignKey("shipment_legs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cartons", sa.Integer(), nullable=False),
        sa.Column("length_cm", sa.Numeric(7, 1)),
        sa.Column("width_cm", sa.Numeric(7, 1)),
        sa.Column("height_cm", sa.Numeric(7, 1)),
        sa.Column("weight_kg", sa.Numeric(8, 2)),
        sa.CheckConstraint("cartons > 0", name="cartons_positive"),
    )
    op.add_column(
        "shipment_lines",
        sa.Column("leg_id", sa.Integer(), sa.ForeignKey("shipment_legs.id", ondelete="CASCADE")),
    )
    op.add_column(
        "shipment_tracking",
        sa.Column("leg_id", sa.Integer(), sa.ForeignKey("shipment_legs.id", ondelete="CASCADE")),
    )
    op.alter_column("shipment_tracking", "shipment_id", nullable=True)

    # Every existing shipment becomes one leg (a cancelled shipment's leg stays Booked:
    # the shipment itself says Cancelled).
    op.execute(
        """
        INSERT INTO shipment_legs (shipment_id, position, destination, fba_shipment_id, amazon_status,
                                   amazon_checked_at, courier, eta, status, received_at)
        SELECT id, 0, destination, fba_shipment_id, amazon_status, amazon_checked_at, courier, eta,
               CASE WHEN status = 'cancelled' THEN 'booked' ELSE status END, received_at
        FROM shipments
        """
    )
    op.execute(
        """
        INSERT INTO shipment_carton_groups (leg_id, position, cartons, length_cm, width_cm, height_cm, weight_kg)
        SELECT l.id, 0, s.cartons, s.carton_length_cm, s.carton_width_cm, s.carton_height_cm,
               CASE WHEN s.weight_kg IS NULL THEN NULL ELSE ROUND(s.weight_kg / s.cartons, 2) END
        FROM shipments s JOIN shipment_legs l ON l.shipment_id = s.id
        WHERE s.cartons IS NOT NULL AND s.cartons > 0
        """
    )
    op.execute(
        "UPDATE shipment_lines SET leg_id = "
        "(SELECT l.id FROM shipment_legs l WHERE l.shipment_id = shipment_lines.shipment_id)"
    )
    op.execute(
        "UPDATE shipment_tracking SET leg_id = "
        "(SELECT l.id FROM shipment_legs l WHERE l.shipment_id = shipment_tracking.shipment_id)"
    )
    for constraint in ("destination_valid", "courier_valid"):
        op.execute(f"ALTER TABLE shipments DROP CONSTRAINT IF EXISTS {constraint}")
    for column in (
        "destination", "cartons", "carton_length_cm", "carton_width_cm", "carton_height_cm", "weight_kg",
        "courier", "fba_shipment_id", "amazon_status", "amazon_checked_at", "received_at",
    ):
        op.drop_column("shipments", column)

    # ---- activity log
    op.create_table(
        "activities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20)),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("user_name", sa.String(200)),
        _created_at(),
    )
    op.create_index("ix_activities_order", "activities", ["order_id"])
    op.create_index("ix_activities_shipment", "activities", ["shipment_id"])
    op.execute(
        """
        INSERT INTO activities (order_id, kind, message, from_status, to_status, user_id, user_name, created_at)
        SELECT order_id, 'status', 'Status changed', from_status, to_status, user_id, user_name, created_at
        FROM purchase_order_history ORDER BY created_at, id
        """
    )
    op.execute(
        """
        INSERT INTO activities (order_id, shipment_id, kind, message, from_status, to_status, user_id, user_name, created_at)
        SELECT s.order_id, h.shipment_id, 'status', 'Shipment status changed', h.from_status, h.to_status,
               h.user_id, h.user_name, h.created_at
        FROM shipment_history h JOIN shipments s ON s.id = h.shipment_id
        ORDER BY h.created_at, h.id
        """
    )
    for statement in activity_status_updates():
        op.execute(statement)
    op.drop_table("shipment_history")
    op.drop_table("purchase_order_history")


def downgrade() -> None:
    raise NotImplementedError(
        "0013 merges shipments into legs and history into the activity log; restore a backup "
        "taken before the upgrade instead of downgrading."
    )
