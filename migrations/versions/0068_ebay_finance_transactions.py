"""eBay Finances API transactions (amounts, types and eBay's references; never buyer details), for
the Monthly report's summary. Only adds an empty table: the next eBay fees sync fills it (a year
back the first time). Nothing existing changes.

Revision ID: 0068
Revises: 0067
Create Date: 2026-10-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ebay_finance_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False),
        sa.Column("transaction_ref", sa.String(100), nullable=False),
        sa.Column("transaction_type", sa.String(40), nullable=False),
        sa.Column("fee_type", sa.String(80), nullable=False, server_default=""),
        sa.Column("status", sa.String(40), nullable=False, server_default=""),
        sa.Column("transaction_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("selling_fees", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("ad_fees", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("fee_types", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("account_id", "transaction_ref", "transaction_type", name="uq_ebay_finance_transaction"),
    )
    op.create_index("ix_ebay_finance_transactions_account_id", "ebay_finance_transactions", ["account_id"])
    op.create_index("ix_ebay_finance_transactions_transaction_date", "ebay_finance_transactions", ["transaction_date"])


def downgrade():
    op.drop_index("ix_ebay_finance_transactions_transaction_date", "ebay_finance_transactions")
    op.drop_index("ix_ebay_finance_transactions_account_id", "ebay_finance_transactions")
    op.drop_table("ebay_finance_transactions")
