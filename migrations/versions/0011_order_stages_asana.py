"""Order stages: Finding supplier -> In production -> Shipped -> Completed (+ Cancelled).

Draft orders become Finding supplier. A new order starts with just its lines and who's
finding the supplier, so supplier, order date, currency and unit prices may be empty
until it moves to production. Adds the assignee, targets and the Asana task link.

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-06
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = "'draft', 'in_production', 'shipped', 'completed', 'cancelled'"
STATUSES = "'finding_supplier', 'in_production', 'shipped', 'completed', 'cancelled'"

# Old order status -> new one (statuses not listed stay as they are).
STATUS_MAP = {"draft": "finding_supplier"}


def status_updates() -> list[str]:
    """The UPDATE statements that move orders to the new statuses (tested in test_order_stages.py)."""
    return [
        f"UPDATE purchase_orders SET status = '{new}' WHERE status = '{old}'"
        for old, new in STATUS_MAP.items()
    ]


def upgrade() -> None:
    op.drop_constraint("status_valid", "purchase_orders", type_="check")
    for statement in status_updates():
        op.execute(statement)
    op.create_check_constraint("status_valid", "purchase_orders", f"status IN ({STATUSES})")
    op.alter_column("purchase_orders", "status", server_default="finding_supplier")

    op.alter_column("purchase_orders", "supplier_id", nullable=True)
    op.alter_column("purchase_orders", "order_date", nullable=True)
    op.alter_column("purchase_orders", "currency", nullable=True)
    op.alter_column("purchase_order_lines", "unit_price", nullable=True)

    op.add_column(
        "purchase_orders",
        sa.Column("assignee_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.add_column("purchase_orders", sa.Column("target_unit_price", sa.Numeric(12, 4)))
    op.add_column("purchase_orders", sa.Column("target_date", sa.Date()))
    op.add_column("purchase_orders", sa.Column("asana_task_gid", sa.String(40)))
    op.add_column("purchase_orders", sa.Column("asana_task_url", sa.String(500)))
    op.add_column("purchase_orders", sa.Column("asana_error", sa.Text()))


def downgrade() -> None:
    for column in ("asana_error", "asana_task_url", "asana_task_gid", "target_date", "target_unit_price", "assignee_id"):
        op.drop_column("purchase_orders", column)
    # Orders still finding a supplier have no supplier / date / prices, which the old
    # schema requires; they go back to Draft only if those are filled in.
    op.execute("UPDATE purchase_order_lines SET unit_price = 0 WHERE unit_price IS NULL")
    op.alter_column("purchase_order_lines", "unit_price", nullable=False)
    op.alter_column("purchase_orders", "status", server_default="draft")
    op.drop_constraint("status_valid", "purchase_orders", type_="check")
    op.execute("UPDATE purchase_orders SET status = 'draft' WHERE status = 'finding_supplier'")
    op.create_check_constraint("status_valid", "purchase_orders", f"status IN ({OLD_STATUSES})")
    op.execute("UPDATE purchase_orders SET order_date = created_at::date WHERE order_date IS NULL")
    op.execute("UPDATE purchase_orders SET currency = 'USD' WHERE currency IS NULL")
    op.alter_column("purchase_orders", "order_date", nullable=False)
    op.alter_column("purchase_orders", "currency", nullable=False)
    # supplier_id stays nullable: there's no supplier to fill in for unfinished orders.
