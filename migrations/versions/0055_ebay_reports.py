"""eBay reports: actual fees per order line and ad charges (Finances API), versioned postage
rates, eBay fee %, each master product's postage rate and entered product cost. Only adds.

Revision ID: 0055
Revises: 0054
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def _who():
    return [sa.Column("created_by", sa.String(320), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())]


def upgrade():
    op.add_column("ebay_accounts", sa.Column("finances_through", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ebay_accounts", sa.Column("finances_synced_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "ebay_line_fees",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False, index=True),
        sa.Column("order_ref", sa.String(100), nullable=False),
        sa.Column("line_ref", sa.String(100), nullable=False),
        sa.Column("transaction_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("final_value_fee", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("ad_fee", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"),
        sa.Column("fee_types", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("account_id", "order_ref", "line_ref", name="uq_ebay_line_fee"),
    )
    op.create_table(
        "ebay_ad_charges",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False, index=True),
        sa.Column("transaction_ref", sa.String(100), nullable=False),
        sa.Column("charge_date", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"),
        sa.Column("fee_type", sa.String(80), nullable=False, server_default=""),
        sa.Column("item_id", sa.String(100), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("account_id", "transaction_ref", name="uq_ebay_ad_charge"),
    )
    op.create_table(
        "ebay_postage_rates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("rate_key", sa.Integer(), nullable=False, index=True),
        sa.Column("carrier", sa.String(80), nullable=False),
        sa.Column("service", sa.String(120), nullable=False),
        sa.Column("parcel_size", sa.String(60), nullable=False, server_default=""),
        sa.Column("max_weight_kg", sa.Numeric(8, 3), nullable=True),
        sa.Column("max_length_cm", sa.Numeric(7, 1), nullable=True),
        sa.Column("max_width_cm", sa.Numeric(7, 1), nullable=True),
        sa.Column("max_height_cm", sa.Numeric(7, 1), nullable=True),
        sa.Column("price", sa.Numeric(10, 2), nullable=False),
        sa.Column("includes_vat", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("effective_from", sa.Date(), nullable=False),
        *_who(),
    )
    op.create_table(
        "ebay_fee_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fee_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        *_who(),
    )
    op.create_table(
        "ebay_product_postage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product_variants.id"), nullable=False, index=True),
        sa.Column("rate_key", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        *_who(),
    )
    op.create_table(
        "ebay_product_costs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product_variants.id"), nullable=False, index=True),
        sa.Column("unit_cost_gbp", sa.Numeric(12, 2), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        *_who(),
    )


def downgrade():
    for table in ("ebay_product_costs", "ebay_product_postage", "ebay_fee_settings", "ebay_postage_rates",
                  "ebay_ad_charges", "ebay_line_fees"):
        op.drop_table(table)
    op.drop_column("ebay_accounts", "finances_synced_at")
    op.drop_column("ebay_accounts", "finances_through")
