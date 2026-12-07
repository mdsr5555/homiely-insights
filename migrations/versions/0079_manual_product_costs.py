"""Products -> Product cost -> Missing product costs: unit costs typed for master products with
no automatic (landed) cost, e.g. bundles. Excluding VAT, with an optional VAT %, dated.

Revision ID: 0079
Revises: 0078
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "manual_product_costs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("variant_id", sa.Integer(), sa.ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("unit_cost_gbp", sa.Numeric(12, 4), nullable=False),
        sa.Column("vat_percent", sa.Numeric(5, 2)),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("created_by", sa.String(320)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("variant_id", "effective_from", name="uq_manual_product_cost_day"),
        sa.CheckConstraint("unit_cost_gbp >= 0", name="manual_cost_not_negative"),
        sa.CheckConstraint("vat_percent IS NULL OR (vat_percent >= 0 AND vat_percent <= 100)", name="manual_cost_vat_range"),
    )
    op.create_index("ix_manual_product_costs_variant_id", "manual_product_costs", ["variant_id"])


def downgrade():
    op.drop_index("ix_manual_product_costs_variant_id", "manual_product_costs")
    op.drop_table("manual_product_costs")
