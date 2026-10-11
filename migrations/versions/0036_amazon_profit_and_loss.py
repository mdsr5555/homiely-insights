"""Amazon Profit & Loss: financial events, settlements, FX rates, fee estimates, product costs
and the company's VAT settings.

Additive only: new tables and three new company_profile columns with defaults, so it's safe
on a live database and quick (company_profile has one row).
"""
from alembic import op
import sqlalchemy as sa

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("company_profile", sa.Column("vat_registered", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("company_profile", sa.Column("vat_rate_uk", sa.Numeric(5, 2), nullable=False, server_default="20"))
    op.add_column("company_profile", sa.Column("vat_rate_fr", sa.Numeric(5, 2), nullable=False, server_default="20"))

    op.create_table(
        "amazon_financial_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("posted_date", sa.Date(), nullable=False),
        sa.Column("marketplace", sa.String(2)),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("charge_type", sa.String(80), nullable=False),
        sa.Column("order_id", sa.String(40)),
        sa.Column("seller_sku", sa.String(100)),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="SET NULL")),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("fx_rate", sa.Numeric(14, 6), nullable=False, server_default="1"),
        sa.Column("amount_gbp", sa.Numeric(14, 2), nullable=False),
    )
    op.create_index("ix_amazon_fin_posted", "amazon_financial_events", ["posted_date", "marketplace"])
    op.create_index("ix_amazon_fin_sku", "amazon_financial_events", ["sku_id", "posted_date"])

    op.create_table(
        "amazon_settlements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("settlement_id", sa.String(40), nullable=False, unique=True),
        sa.Column("marketplace", sa.String(2)),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deposit_date", sa.DateTime(timezone=True)),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("report_id", sa.String(40)),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "amazon_settlement_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("settlement_id", sa.Integer(), sa.ForeignKey("amazon_settlements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("transaction_type", sa.String(80)),
        sa.Column("amount_type", sa.String(80)),
        sa.Column("amount_description", sa.String(120)),
        sa.Column("order_id", sa.String(40)),
        sa.Column("seller_sku", sa.String(100)),
        sa.Column("posted_date", sa.Date()),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("is_reserve", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_amazon_settlement_lines_settlement_id", "amazon_settlement_lines", ["settlement_id"])

    op.create_table(
        "amazon_fx_rates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("rate_to_gbp", sa.Numeric(14, 6), nullable=False),
        sa.Column("source", sa.String(40), nullable=False, server_default="ECB"),
        sa.UniqueConstraint("currency", "date", name="uq_amazon_fx_currency_date"),
    )
    op.create_table(
        "amazon_fee_estimates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("seller_sku", sa.String(100), nullable=False),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("price", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("referral_fee", sa.Numeric(14, 2), nullable=False),
        sa.Column("fba_fee", sa.Numeric(14, 2), nullable=False),
        sa.Column("other_fees", sa.Numeric(14, 2), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("error", sa.Text()),
        sa.UniqueConstraint("seller_sku", "marketplace", name="uq_amazon_fee_estimate"),
    )
    op.create_table(
        "product_costs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("variant_id", sa.Integer(), sa.ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("unit_cost_gbp", sa.Numeric(12, 4), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by", sa.String(320)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("variant_id", "effective_from", name="uq_product_cost_variant_date"),
        sa.CheckConstraint("unit_cost_gbp >= 0", name="product_cost_not_negative"),
    )
    op.create_index("ix_product_costs_variant_id", "product_costs", ["variant_id"])


def downgrade():
    op.drop_index("ix_product_costs_variant_id", table_name="product_costs")
    op.drop_table("product_costs")
    op.drop_table("amazon_fee_estimates")
    op.drop_table("amazon_fx_rates")
    op.drop_index("ix_amazon_settlement_lines_settlement_id", table_name="amazon_settlement_lines")
    op.drop_table("amazon_settlement_lines")
    op.drop_table("amazon_settlements")
    op.drop_index("ix_amazon_fin_sku", table_name="amazon_financial_events")
    op.drop_index("ix_amazon_fin_posted", table_name="amazon_financial_events")
    op.drop_table("amazon_financial_events")
    op.drop_column("company_profile", "vat_rate_fr")
    op.drop_column("company_profile", "vat_rate_uk")
    op.drop_column("company_profile", "vat_registered")
