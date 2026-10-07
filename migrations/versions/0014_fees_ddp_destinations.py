"""Order fees, DDP delivery destinations, Asana comments waiting to be sent.

- Orders get a labelling fee and a platform fee (default 0), and `asana_pending` (comments
  for the Asana task that couldn't be posted yet).
- DDP orders get delivery destinations (`ddp_destinations`, `ddp_destination_lines`): one per
  destination with an address, FBA shipment ID (Amazon) and units per SKU. Each existing DDP
  order gets one per destination in its planned split (or with an address), with the split's
  units; completed orders' destinations count as received. The old per-order address columns
  are dropped.
- One-off: Asana tasks the old behaviour completed on Submit are re-opened for orders that
  aren't completed (in production or ready for shipment). Best effort: if Asana isn't set up
  or doesn't answer, the upgrade carries on (run scripts/reopen_asana_tasks.py later).

Revision ID: 0014
Revises: 0013
Create Date: 2026-10-07
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESTINATIONS = "'amazon_uk', 'amazon_fr', 'private_uk'"
# destination -> the order line's planned split column
SPLIT_COLUMNS = {"amazon_uk": "split_amazon_uk", "amazon_fr": "split_amazon_fr", "private_uk": "split_private_uk"}
# Orders whose Asana task the old Submit completed, and that aren't completed in the app.
REOPEN_STATUSES = ("in_production", "ready_for_shipment")


def destination_inserts() -> list[str]:
    """SQL that gives every existing DDP order its delivery destinations (tested in
    test_fees_ddp_asana.py)."""
    statements = []
    for position, (destination, column) in enumerate(SPLIT_COLUMNS.items()):
        statements.append(
            f"""
            INSERT INTO ddp_destinations (order_id, position, destination, address, received_at)
            SELECT o.id, {position}, '{destination}', o.ddp_address_{destination},
                   CASE WHEN o.status = 'completed' THEN CURRENT_TIMESTAMP END
            FROM purchase_orders o
            WHERE o.incoterm = 'DDP' AND (
                o.ddp_address_{destination} IS NOT NULL OR EXISTS (
                    SELECT 1 FROM purchase_order_lines l WHERE l.order_id = o.id AND COALESCE(l.{column}, 0) > 0))
            """
        )
        statements.append(
            f"""
            INSERT INTO ddp_destination_lines (destination_id, position, sku_id, units, received_units)
            SELECT d.id, MIN(l.position), l.sku_id, SUM(l.{column}),
                   CASE WHEN o.status = 'completed' THEN SUM(l.{column}) END
            FROM ddp_destinations d
            JOIN purchase_orders o ON o.id = d.order_id
            JOIN purchase_order_lines l ON l.order_id = o.id
            WHERE d.destination = '{destination}' AND COALESCE(l.{column}, 0) > 0
            GROUP BY d.id, l.sku_id, o.status
            """
        )
    return statements


def reopen_asana_tasks(bind) -> None:
    """Re-open the Asana tasks of orders in production or ready for shipment. Never fails
    the upgrade."""
    try:
        from app.services import asana

        if not asana.configured():
            print("Asana isn't set up: no tasks to re-open.")
            return
        statuses = ", ".join(f"'{s}'" for s in REOPEN_STATUSES)
        gids = [
            row[0]
            for row in bind.execute(sa.text(
                f"SELECT asana_task_gid FROM purchase_orders WHERE asana_task_gid IS NOT NULL AND status IN ({statuses})"
            ))
        ]
        reopened, failed = asana.reopen_tasks(gids)
        print(f"Asana: re-opened {reopened} task(s)" + (f"; {len(failed)} failed: {', '.join(failed)}" if failed else "."))
    except Exception as exc:  # noqa: BLE001 - Asana must never stop the upgrade
        print(f"Asana tasks weren't re-opened ({exc}). Run scripts/reopen_asana_tasks.py later.")


def upgrade() -> None:
    # ---- fees and Asana comments still to send
    for column in ("labelling_fee", "platform_fee"):
        op.add_column("purchase_orders", sa.Column(column, sa.Numeric(12, 2), nullable=False, server_default="0"))
    op.add_column("purchase_orders", sa.Column("asana_pending", sa.Text()))

    # ---- DDP delivery destinations
    op.create_table(
        "ddp_destinations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("destination", sa.String(12), nullable=False),
        sa.Column("address", sa.Text()),
        sa.Column("fc_code", sa.String(10)),
        sa.Column("fba_shipment_id", sa.String(20)),
        sa.Column("amazon_status", sa.String(30)),
        sa.Column("amazon_checked_at", sa.DateTime(timezone=True)),
        sa.Column("received_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"destination IN ({DESTINATIONS})", name="ddp_destination_valid"),
    )
    op.create_index("ix_ddp_destinations_order", "ddp_destinations", ["order_id"])
    op.create_table(
        "ddp_destination_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "destination_id", sa.Integer(), sa.ForeignKey("ddp_destinations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("received_units", sa.Integer()),
        sa.CheckConstraint("units > 0", name="ddp_line_units_positive"),
    )
    for statement in destination_inserts():
        op.execute(statement)
    for destination in SPLIT_COLUMNS:
        op.drop_column("purchase_orders", f"ddp_address_{destination}")

    # ---- Asana: one task for the whole order
    reopen_asana_tasks(op.get_bind())


def downgrade() -> None:
    """DDP orders get one address per destination back (from their delivery destinations);
    the destinations, fees and waiting Asana comments go. Re-opened Asana tasks stay open."""
    for destination in SPLIT_COLUMNS:
        op.add_column("purchase_orders", sa.Column(f"ddp_address_{destination}", sa.Text()))
        op.execute(
            f"UPDATE purchase_orders SET ddp_address_{destination} = (SELECT d.address FROM ddp_destinations d "
            f"WHERE d.order_id = purchase_orders.id AND d.destination = '{destination}' "
            f"AND d.address IS NOT NULL ORDER BY d.position, d.id LIMIT 1)"
        )
    op.drop_table("ddp_destination_lines")
    op.drop_index("ix_ddp_destinations_order", "ddp_destinations")
    op.drop_table("ddp_destinations")
    for column in ("asana_pending", "platform_fee", "labelling_fee"):
        op.drop_column("purchase_orders", column)
