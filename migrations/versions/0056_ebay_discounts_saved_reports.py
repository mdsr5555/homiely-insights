"""eBay: each sale line's discount (multi-buy, promotion), so reports use what was actually paid;
saved monthly reports (the costs and postage entered for a month). Queues one re-read of the last
400 days of eBay orders for each connected account (the worker runs it, as the Sync buttons do),
so sales already stored get their discounts. Only adds.

Revision ID: 0056
Revises: 0055
Create Date: 2026-10-20
"""
import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ebay_order_lines", sa.Column("discount", sa.Numeric(12, 2), nullable=True))
    op.create_table(
        "ebay_saved_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("month", sa.Date(), nullable=False, index=True),
        sa.Column("vat", sa.String(3), nullable=False, server_default="inc"),
        sa.Column("data", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("totals", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("saved_by", sa.String(320), nullable=False, server_default=""),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute("""
        INSERT INTO ebay_sync_runs (account_id, kind, status, started_at, records)
        SELECT a.id, 'resync', 'queued', CURRENT_TIMESTAMP, 0 FROM ebay_accounts a
        WHERE a.status = 'connected' AND NOT EXISTS (
            SELECT 1 FROM ebay_sync_runs r WHERE r.account_id = a.id AND r.kind = 'resync' AND r.status IN ('queued', 'running'))
    """)


def downgrade():
    op.drop_table("ebay_saved_reports")
    op.drop_column("ebay_order_lines", "discount")
