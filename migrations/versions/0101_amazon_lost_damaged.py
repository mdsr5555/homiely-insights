"""Reports → Amazon → Lost & Damaged: Amazon's inventory ledger adjustments and its reimbursements.

Revision ID: 0101
Revises: 0100
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "amazon_ledger_adjustments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="SET NULL")),
        sa.Column("seller_sku", sa.String(200), nullable=False),
        sa.Column("fnsku", sa.String(20)),
        sa.Column("asin", sa.String(20)),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(10), nullable=False),
        sa.Column("disposition", sa.String(40)),
        sa.Column("fulfillment_center", sa.String(20)),
        sa.Column("reference_id", sa.String(60)),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_amazon_ledger_adjustments_day", "amazon_ledger_adjustments", ["marketplace", "date"])
    op.create_table(
        "amazon_reimbursements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marketplace", sa.String(2), nullable=False),
        sa.Column("approval_date", sa.Date(), nullable=False),
        sa.Column("reimbursement_id", sa.String(40), nullable=False),
        sa.Column("case_id", sa.String(40)),
        sa.Column("order_id", sa.String(40)),
        sa.Column("reason", sa.String(60), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="SET NULL")),
        sa.Column("seller_sku", sa.String(200), nullable=False),
        sa.Column("fnsku", sa.String(20)),
        sa.Column("asin", sa.String(20)),
        sa.Column("condition", sa.String(40)),
        sa.Column("currency", sa.String(3)),
        sa.Column("amount_per_unit", sa.Numeric(12, 2)),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("quantity_cash", sa.Integer(), nullable=False),
        sa.Column("quantity_inventory", sa.Integer(), nullable=False),
        sa.Column("original_reimbursement_id", sa.String(40)),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("reimbursement_id", "seller_sku", "reason", name="uq_amazon_reimbursements"),
    )
    op.create_index("ix_amazon_reimbursements_day", "amazon_reimbursements", ["marketplace", "approval_date"])


def downgrade():
    op.drop_index("ix_amazon_reimbursements_day", table_name="amazon_reimbursements")
    op.drop_table("amazon_reimbursements")
    op.drop_index("ix_amazon_ledger_adjustments_day", table_name="amazon_ledger_adjustments")
    op.drop_table("amazon_ledger_adjustments")
