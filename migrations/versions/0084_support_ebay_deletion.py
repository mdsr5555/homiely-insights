"""Support, step 2: eBay Marketplace Account Deletion notifications counted per day
(support_ebay_deletion_days). Counts only: never who a notification was about.

Revision ID: 0084
Revises: 0083
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "support_ebay_deletion_days",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("received", sa.Integer(), nullable=False),
        sa.Column("verified", sa.Integer(), nullable=False),
        sa.Column("refused", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("rows_deleted", sa.Integer(), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True)),
        schema="support",
    )


def downgrade():
    op.drop_table("support_ebay_deletion_days", schema="support")
