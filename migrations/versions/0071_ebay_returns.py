"""eBay returns (Returns -> eBay returns): return requests from eBay's Post-Order API, eBay's own
references and amounts only (no buyer details). Finance transactions keep the eBay order they
name, so a return's charges (postage labels, fees) can be found; finances_through is cleared so
the next fees sync reads the last year again and fills it in.

Revision ID: 0071
Revises: 0070
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ebay_returns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("ebay_accounts.id"), nullable=False),
        sa.Column("return_ref", sa.String(40), nullable=False),
        sa.Column("order_ref", sa.String(100), nullable=False, server_default=""),
        sa.Column("item_ref", sa.String(40), nullable=False, server_default=""),
        sa.Column("transaction_ref", sa.String(40), nullable=False, server_default=""),
        sa.Column("variation_id", sa.Integer(), sa.ForeignKey("ebay_listing_variations.id"), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("reason", sa.String(60), nullable=False, server_default=""),
        sa.Column("return_type", sa.String(40), nullable=False, server_default=""),
        sa.Column("state", sa.String(60), nullable=False, server_default=""),
        sa.Column("status", sa.String(60), nullable=False, server_default=""),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refund_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("account_id", "return_ref", name="uq_ebay_return"),
    )
    for column in ("account_id", "order_ref", "variation_id", "opened_at"):
        op.create_index(f"ix_ebay_returns_{column}", "ebay_returns", [column])
    op.add_column("ebay_accounts", sa.Column("returns_synced_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ebay_finance_transactions", sa.Column("order_ref", sa.String(100), nullable=True))
    op.create_index("ix_ebay_finance_transactions_order_ref", "ebay_finance_transactions", ["order_ref"])
    op.execute("UPDATE ebay_accounts SET finances_through = NULL")


def downgrade():
    op.drop_index("ix_ebay_finance_transactions_order_ref", table_name="ebay_finance_transactions")
    with op.batch_alter_table("ebay_finance_transactions") as batch:
        batch.drop_column("order_ref")
    with op.batch_alter_table("ebay_accounts") as batch:
        batch.drop_column("returns_synced_at")
    for column in ("account_id", "order_ref", "variation_id", "opened_at"):
        op.drop_index(f"ix_ebay_returns_{column}", table_name="ebay_returns")
    op.drop_table("ebay_returns")
