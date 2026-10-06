"""Complete with shortfall: what an order completed short never shipped or received, and why.

Revision ID: 0016
Revises: 0015
Create Date: 2026-10-09
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("purchase_orders", sa.Column("shortfall", sa.Text()))
    op.add_column("purchase_orders", sa.Column("shortfall_reason", sa.Text()))


def downgrade() -> None:
    op.drop_column("purchase_orders", "shortfall_reason")
    op.drop_column("purchase_orders", "shortfall")
