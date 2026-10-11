"""The expected ready date is now worked out (deposit paid date + production lead time), not
typed. Existing orders with a typed ready date but no lead time get lead time = expected ready
date − order date, so the next save works their date out the same way; their dates aren't
changed here.

Revision ID: 0024
Revises: 0023
Create Date: 2026-10-08
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Nothing to undo: the lead times can stay (the column is 0023's) and no date was changed.
DOWNGRADE_NOOP = "data only: lead times filled in, dates untouched"


def lead_time_updates(dialect: str) -> list[str]:
    """The UPDATE that fills in the lead times (tested in test_ready_dates.py on SQLite)."""
    days = ("expected_ready_date - order_date" if dialect == "postgresql"
            else "CAST(julianday(expected_ready_date) - julianday(order_date) AS INTEGER)")
    return [
        f"UPDATE purchase_orders SET lead_time_days = {days} "
        "WHERE lead_time_days IS NULL AND expected_ready_date IS NOT NULL AND order_date IS NOT NULL"
    ]


def upgrade() -> None:
    for statement in lead_time_updates(op.get_bind().dialect.name):
        op.execute(statement)


def downgrade() -> None:
    pass  # see DOWNGRADE_NOOP
