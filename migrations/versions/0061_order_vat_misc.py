"""Orders: VAT and miscellaneous charges (Payments), both off unless ticked: a % of the goods or
a fixed USD / GBP amount, converted at the ECB rate on the order date when the order's currency
differs (services/order_charges.py). Only adds: existing orders have neither, so their totals,
deposits and balances don't change.

Revision ID: 0061
Revises: 0060
Create Date: 2026-10-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def _columns(prefix):
    return [
        sa.Column(f"{prefix}_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(f"{prefix}_type", sa.String(8), nullable=True),
        sa.Column(f"{prefix}_value", sa.Numeric(12, 2), nullable=True),
        sa.Column(f"{prefix}_converted", sa.Numeric(12, 2), nullable=True),
        sa.Column(f"{prefix}_rate", sa.Numeric(14, 6), nullable=True),
        sa.Column(f"{prefix}_rate_date", sa.Date(), nullable=True),
    ]


def upgrade():
    for column in _columns("vat") + _columns("misc") + [sa.Column("misc_description", sa.String(200), nullable=True)]:
        op.add_column("purchase_orders", column)


def downgrade():
    with op.batch_alter_table("purchase_orders") as batch:
        for column in _columns("vat") + _columns("misc"):
            batch.drop_column(column.name)
        batch.drop_column("misc_description")
