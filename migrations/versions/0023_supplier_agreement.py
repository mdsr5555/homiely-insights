"""The Supplier Agreement's data: supplier registration and representative, the order's
forwarder, port, lead and delivery times, balance terms and sample cost, each line's product
name, material, colour and size, the SKU's catalog material, and the agreement terms versions.

Revision ID: 0023
Revises: 0022
Create Date: 2026-10-09
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUPPLIER_COLUMNS = (("registration_number", 50), ("representative_name", 200), ("representative_title", 200))
LINE_COLUMNS = (("product_name", 200), ("material", 200), ("colour", 100), ("size", 100))


def upgrade() -> None:
    for name, length in SUPPLIER_COLUMNS:
        op.add_column("suppliers", sa.Column(name, sa.String(length)))
    op.add_column("purchase_orders", sa.Column(
        "forwarder_id", sa.Integer(), sa.ForeignKey("suppliers.id", ondelete="SET NULL", name="fk_orders_forwarder")))
    op.add_column("purchase_orders", sa.Column("port_of_loading", sa.String(100)))
    op.add_column("purchase_orders", sa.Column("lead_time_days", sa.Integer()))
    op.add_column("purchase_orders", sa.Column("domestic_delivery_days", sa.String(20)))
    op.add_column("purchase_orders", sa.Column(
        "balance_terms", sa.String(20), nullable=False, server_default="before_shipment"))
    op.add_column("purchase_orders", sa.Column("sample_cost", sa.Numeric(12, 2)))
    for name, length in LINE_COLUMNS:
        op.add_column("purchase_order_lines", sa.Column(name, sa.String(length)))
    op.add_column("skus", sa.Column("material", sa.String(200)))
    op.create_table(
        "agreement_terms",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False, unique=True),
        sa.Column("clauses", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("agreement_terms")
    op.drop_column("skus", "material")
    for name, _ in reversed(LINE_COLUMNS):
        op.drop_column("purchase_order_lines", name)
    for name in ("sample_cost", "balance_terms", "domestic_delivery_days", "lead_time_days", "port_of_loading"):
        op.drop_column("purchase_orders", name)
    op.drop_constraint("fk_orders_forwarder", "purchase_orders", type_="foreignkey")
    op.drop_column("purchase_orders", "forwarder_id")
    for name, _ in reversed(SUPPLIER_COLUMNS):
        op.drop_column("suppliers", name)
