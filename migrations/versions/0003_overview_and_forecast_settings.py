"""Show-in-overview flag on SKUs, and global forecast settings.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-05
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "skus",
        sa.Column("show_in_overview", sa.Boolean(), nullable=False, server_default="false"),
    )

    op.create_table(
        "forecast_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("lead_time_days", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("safety_days", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("target_cover_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("history_days", sa.Integer(), nullable=False, server_default="180"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("id = 1", name="single_row"),
    )
    op.execute("INSERT INTO forecast_settings (id) VALUES (1)")


def downgrade() -> None:
    op.drop_table("forecast_settings")
    op.drop_column("skus", "show_in_overview")
