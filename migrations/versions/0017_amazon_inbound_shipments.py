"""Amazon's FBA inbound shipments, cached with each inventory sync (Overview panel).

Revision ID: 0017
Revises: 0016
Create Date: 2026-10-10
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "amazon_inbound_shipments",
        sa.Column("fba_id", sa.String(20), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("name", sa.String(300)),
        sa.Column("fc_code", sa.String(10)),
        sa.Column("status", sa.String(30)),
        sa.Column("tracking_kind", sa.String(10)),
        sa.Column("has_tracking", sa.Boolean()),
        sa.Column("units_shipped", sa.Integer()),
        sa.Column("units_received", sa.Integer()),
        sa.Column("plan_id", sa.String(80)),
        sa.Column("source", sa.String(12), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("amazon_inbound_shipments")
