"""Per-line target prices, test orders, ready date, platform fee %, one-time form tokens.

- The order-level target unit price moves onto each of the order's lines, then goes.
- Orders get `is_test` / `test_reason` (super admin "Override for testing"), `ready_at` (when
  marked Ready for shipment; filled in from the activity log for existing orders) and
  `platform_fee_type` (amount or percent; existing fees are amounts).
- `form_submissions`: one-time form tokens already used, so a double click can't save twice.
- Shipment legs without an ETA get their shipment's (each leg now has its own, required);
  each shipment's ETA becomes its earliest leg's.

Revision ID: 0015
Revises: 0014
Create Date: 2026-10-08
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def target_price_updates() -> list[str]:
    """Copy each order's target unit price onto its lines (tested in test_targets_dates_tokens.py)."""
    return [
        "UPDATE purchase_order_lines SET target_unit_price = ("
        "SELECT o.target_unit_price FROM purchase_orders o WHERE o.id = purchase_order_lines.order_id) "
        "WHERE target_unit_price IS NULL"
    ]


def ready_at_updates() -> list[str]:
    """When each order still Ready for shipment (or later) was marked so, from the activity log."""
    return [
        "UPDATE purchase_orders SET ready_at = ("
        "SELECT MAX(a.created_at) FROM activities a WHERE a.order_id = purchase_orders.id "
        "AND a.shipment_id IS NULL AND a.to_status = 'ready_for_shipment') "
        "WHERE status IN ('ready_for_shipment', 'completed')"
    ]


def leg_eta_updates() -> list[str]:
    return [
        "UPDATE shipment_legs SET eta = (SELECT s.eta FROM shipments s WHERE s.id = shipment_legs.shipment_id) "
        "WHERE eta IS NULL",
        "UPDATE shipments SET eta = (SELECT MIN(l.eta) FROM shipment_legs l WHERE l.shipment_id = shipments.id) "
        "WHERE EXISTS (SELECT 1 FROM shipment_legs l WHERE l.shipment_id = shipments.id AND l.eta IS NOT NULL)",
    ]


def upgrade() -> None:
    op.add_column("purchase_order_lines", sa.Column("target_unit_price", sa.Numeric(12, 4)))
    for statement in target_price_updates():
        op.execute(statement)
    op.drop_column("purchase_orders", "target_unit_price")

    op.add_column("purchase_orders", sa.Column("platform_fee_type", sa.String(10), nullable=False, server_default="amount"))
    op.add_column("purchase_orders", sa.Column("ready_at", sa.DateTime(timezone=True)))
    op.add_column("purchase_orders", sa.Column("is_test", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("purchase_orders", sa.Column("test_reason", sa.Text()))
    for statement in ready_at_updates():
        op.execute(statement)

    op.create_table(
        "form_submissions",
        sa.Column("token", sa.String(64), primary_key=True),
        sa.Column("purpose", sa.String(40), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("result", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    for statement in leg_eta_updates():
        op.execute(statement)


def downgrade() -> None:
    """Target prices go back onto the order (the highest of its lines'); test orders, ready
    dates, the fee type and form tokens go. Leg ETAs filled in by the upgrade stay."""
    op.drop_table("form_submissions")
    for column in ("test_reason", "is_test", "ready_at", "platform_fee_type"):
        op.drop_column("purchase_orders", column)
    op.add_column("purchase_orders", sa.Column("target_unit_price", sa.Numeric(12, 4)))
    op.execute(
        "UPDATE purchase_orders SET target_unit_price = ("
        "SELECT MAX(l.target_unit_price) FROM purchase_order_lines l WHERE l.order_id = purchase_orders.id)"
    )
    op.drop_column("purchase_order_lines", "target_unit_price")
