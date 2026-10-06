"""Suppliers, purchase orders (lines, history, attachments) and FBA/FBM on SKUs.

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-05
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = "'draft', 'confirmed', 'in_production', 'ready', 'partly_shipped', 'shipped', 'closed', 'cancelled'"
CURRENCIES = "'USD', 'CNY', 'GBP'"


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.add_column("skus", sa.Column("fulfillment_channel", sa.String(3)))

    op.create_table(
        "suppliers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("type", sa.String(10), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("company", sa.String(200)),
        sa.Column("address", sa.Text()),
        sa.Column("city", sa.String(100)),
        sa.Column("country", sa.String(100)),
        sa.Column("contact_person", sa.String(200)),
        sa.Column("email", sa.String(320)),
        sa.Column("phone", sa.String(100)),
        sa.Column("website", sa.String(500)),
        sa.Column("notes", sa.Text()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("default_currency", sa.String(3)),
        sa.Column("default_production_days", sa.Integer()),
        _created_at(),
        sa.CheckConstraint("type IN ('goods', 'forwarder')", name="type_valid"),
        sa.CheckConstraint(f"default_currency IS NULL OR default_currency IN ({CURRENCIES})", name="currency_valid"),
    )

    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("po_number", sa.String(20), nullable=False, unique=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("deposit_type", sa.String(10)),
        sa.Column("deposit_value", sa.Numeric(12, 2)),
        sa.Column("deposit_paid_date", sa.Date()),
        sa.Column("balance_paid_date", sa.Date()),
        sa.Column("expected_ready_date", sa.Date()),
        sa.Column("notes", sa.Text()),
        sa.Column("packaging_notes", sa.Text()),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="status_valid"),
        sa.CheckConstraint(f"currency IN ({CURRENCIES})", name="currency_valid"),
        sa.CheckConstraint("deposit_type IS NULL OR deposit_type IN ('percent', 'amount')", name="deposit_type_valid"),
        sa.UniqueConstraint("year", "seq", name="uq_purchase_orders_year_seq"),
    )

    op.create_table(
        "purchase_order_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id"), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 4), nullable=False),
        sa.Column("units_per_carton", sa.Integer()),
        sa.Column("carton_length_cm", sa.Numeric(7, 1)),
        sa.Column("carton_width_cm", sa.Numeric(7, 1)),
        sa.Column("carton_height_cm", sa.Numeric(7, 1)),
        sa.Column("carton_weight_kg", sa.Numeric(7, 2)),
        sa.Column("split_amazon_uk", sa.Integer()),
        sa.Column("split_amazon_fr", sa.Integer()),
        sa.Column("split_private_uk", sa.Integer()),
        sa.Column("shipped_units", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("units > 0", name="units_positive"),
        sa.CheckConstraint("unit_price >= 0", name="price_not_negative"),
    )
    op.create_index("ix_purchase_order_lines_sku", "purchase_order_lines", ["sku_id"])

    op.create_table(
        "purchase_order_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("user_name", sa.String(200)),
        _created_at(),
    )

    op.create_table(
        "purchase_order_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("stored_name", sa.String(100), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _created_at(),
    )


def downgrade() -> None:
    op.drop_table("purchase_order_attachments")
    op.drop_table("purchase_order_history")
    op.drop_index("ix_purchase_order_lines_sku", "purchase_order_lines")
    op.drop_table("purchase_order_lines")
    op.drop_table("purchase_orders")
    op.drop_table("suppliers")
    op.drop_column("skus", "fulfillment_channel")
