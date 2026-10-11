"""eBay: the production keyset is exempt from account deletion notifications (we don't keep buyer
data), so the notices table from 0041 goes; each order line keeps its price and currency.

Revision ID: 0042
Revises: 0041
Create Date: 2026-10-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_table("ebay_deletion_notices")
    with op.batch_alter_table("ebay_order_lines") as table:
        table.add_column(sa.Column("price", sa.Numeric(12, 2)))
        table.add_column(sa.Column("currency", sa.String(3)))


def downgrade():
    with op.batch_alter_table("ebay_order_lines") as table:
        table.drop_column("currency")
        table.drop_column("price")
    op.create_table(
        "ebay_deletion_notices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("notification_id", sa.String(100), nullable=False, unique=True),
        sa.Column("user_hash", sa.String(64), nullable=False),
        sa.Column("matched_accounts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )
