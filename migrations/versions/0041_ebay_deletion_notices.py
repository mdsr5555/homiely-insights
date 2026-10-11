"""eBay Marketplace Account Deletion notices we've acted on (only a hash of the eBay user ID).

Superseded by 0042 (the production keyset is exempt: we keep no buyer data), which drops it.

Revision ID: 0041
Revises: 0040
Create Date: 2026-10-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ebay_deletion_notices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("notification_id", sa.String(100), nullable=False, unique=True),
        sa.Column("user_hash", sa.String(64), nullable=False),
        sa.Column("matched_accounts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("ebay_deletion_notices")
