"""Support → eBay: the parcel's tracking status, sending replies, and autonomy levels.

support_threads gets the tracking status eBay gives on an item not received inquiry or an
escalated case (e.g. DELIVERED, IN_TRANSIT) and when it was read.
support_autonomy holds each case type's level (0 shadow, 1 approve to send, 2 auto-reply), set
only by the owner in Settings; a case type with no row is Level 0.
support_sends records every reply sent to eBay (approved by a person or automatic), or refused,
for the History and the "one reply in 2 hours" rule. Its text goes with its conversation and
after 90 days at most (app/support/sending.py registers it with app/support/privacy.py).

Revision ID: 0090
Revises: 0089
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    with op.batch_alter_table("support_threads", schema=S) as table:
        table.add_column(sa.Column("tracking_status", sa.String(60), nullable=True))
        table.add_column(sa.Column("tracking_status_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "support_autonomy",
        sa.Column("case_type", sa.String(40), primary_key=True),
        sa.Column("level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("level BETWEEN 0 AND 2", name="ck_support_autonomy_level"),
        schema=S,
    )
    op.create_table(
        "support_sends",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("thread_id", sa.Integer(), sa.ForeignKey(f"{S}.support_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("proposal_id", sa.Integer(), sa.ForeignKey(f"{S}.support_proposals.id", ondelete="SET NULL"), nullable=True),
        sa.Column("case_type", sa.String(40), nullable=True),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("outcome", sa.String(10), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("edited", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error", sa.String(300), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=S,
    )
    op.create_index("ix_support_sends_thread", "support_sends", ["thread_id"], schema=S)
    op.create_index("ix_support_sends_at", "support_sends", ["at"], schema=S)


def downgrade():
    op.drop_index("ix_support_sends_at", table_name="support_sends", schema=S)
    op.drop_index("ix_support_sends_thread", table_name="support_sends", schema=S)
    op.drop_table("support_sends", schema=S)
    op.drop_table("support_autonomy", schema=S)
    with op.batch_alter_table("support_threads", schema=S) as table:
        table.drop_column("tracking_status_at")
        table.drop_column("tracking_status")
