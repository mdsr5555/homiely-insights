"""Storage costs entered by hand per month (Profit & Loss), a freight forwarder's own volumetric
divisors, and a per-employee pension switch (everyone "No pension" unless they already had
pension percentages).

Additive only.

Revision ID: 0040
Revises: 0039
Create Date: 2026-10-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "storage_costs",
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("amount_gbp", sa.Numeric(12, 2), nullable=False),
        sa.Column("notes", sa.String(300)),
        sa.Column("updated_by", sa.String(320)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount_gbp >= 0", name="storage_cost_not_negative"),
    )
    with op.batch_alter_table("suppliers") as table:
        table.add_column(sa.Column("volumetric_divisors", sa.Text()))
    with op.batch_alter_table("employees", schema="hr") as table:
        table.add_column(sa.Column("pension", sa.String(10), nullable=False, server_default="none"))
    op.execute("UPDATE hr.employees SET pension = 'scheme' "
               "WHERE COALESCE(pension_employee_pct, 0) > 0 OR COALESCE(pension_employer_pct, 0) > 0")


def downgrade():
    with op.batch_alter_table("employees", schema="hr") as table:
        table.drop_column("pension")
    with op.batch_alter_table("suppliers") as table:
        table.drop_column("volumetric_divisors")
    op.drop_table("storage_costs")
