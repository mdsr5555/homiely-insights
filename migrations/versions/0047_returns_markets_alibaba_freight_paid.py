"""Returns under their own order's marketplace (amazon_order_markets, and each return's order key
and how its marketplace was decided); Alibaba links on orders and shipments; freight paid and
its date on shipments; money rounded to the cent (unit and target prices, freight rates).

Revision ID: 0047
Revises: 0046
Create Date: 2026-10-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_order_markets",
        sa.Column("order_key", sa.String(64), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=True),
        sa.CheckConstraint("marketplace IN ('UK','FR')", name="order_market_valid"),
    )
    op.add_column("amazon_returns", sa.Column("order_key", sa.String(64), nullable=True))
    op.add_column("amazon_returns", sa.Column("attributed_by", sa.String(10), nullable=True))
    op.add_column("purchase_orders", sa.Column("alibaba_url", sa.String(500), nullable=True))
    op.add_column("shipments", sa.Column("alibaba_url", sa.String(500), nullable=True))
    op.add_column("shipments", sa.Column("freight_paid", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("shipments", sa.Column("freight_paid_on", sa.Date(), nullable=True))
    # Money is kept to the cent from now on; totals are sums of the rounded lines.
    op.execute("UPDATE purchase_order_lines SET unit_price = ROUND(unit_price, 2) WHERE unit_price IS NOT NULL")
    op.execute("UPDATE purchase_order_lines SET target_unit_price = ROUND(target_unit_price, 2) WHERE target_unit_price IS NOT NULL")
    op.execute("UPDATE shipment_legs SET rate_per_kg = ROUND(rate_per_kg, 2) WHERE rate_per_kg IS NOT NULL")


def downgrade():
    # The rounding to the cent isn't undone (the extra decimals are gone).
    op.drop_column("shipments", "freight_paid_on")
    op.drop_column("shipments", "freight_paid")
    op.drop_column("shipments", "alibaba_url")
    op.drop_column("purchase_orders", "alibaba_url")
    op.drop_column("amazon_returns", "attributed_by")
    op.drop_column("amazon_returns", "order_key")
    op.drop_table("amazon_order_markets")
