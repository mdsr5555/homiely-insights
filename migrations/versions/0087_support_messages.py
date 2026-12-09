"""Support, step 3b: eBay messages (the Message API) in the inbox.

support_threads gets the other party of a message conversation (a buyer's eBay username: buyer
data, kept at most 90 days and forgotten when eBay says so: app/support/privacy.py), the latest
message's ID and time, and eBay's unread count; source_ref grows to hold eBay's conversation IDs.
support_messages holds each message (who sent it, the text, attachments' names and links).

Revision ID: 0087
Revises: 0086
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    with op.batch_alter_table("support_threads", schema=S) as table:
        table.alter_column("source_ref", type_=sa.String(120), existing_type=sa.String(60), existing_nullable=False)
        table.add_column(sa.Column("buyer", sa.String(200)))
        table.add_column(sa.Column("last_message_id", sa.String(100)))
        table.add_column(sa.Column("last_message_at", sa.DateTime(timezone=True)))
        table.add_column(sa.Column("unread", sa.Integer(), nullable=False, server_default="0"))
    op.create_index("ix_support_threads_buyer", "support_threads", ["buyer"], schema=S)
    op.create_table(
        "support_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("thread_id", sa.Integer(), sa.ForeignKey(f"{S}.support_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message_id", sa.String(100), nullable=False),
        sa.Column("from_us", sa.Boolean(), nullable=False),
        sa.Column("sender", sa.String(200)),
        sa.Column("subject", sa.String(500)),
        sa.Column("body", sa.Text()),
        sa.Column("media", sa.Text()),  # JSON: [{name, type, url}]
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("thread_id", "message_id", name="uq_support_message"),
        schema=S,
    )
    op.create_index("ix_support_messages_thread", "support_messages", ["thread_id", "sent_at"], schema=S)
    op.create_index("ix_support_messages_sent", "support_messages", ["sent_at"], schema=S)


def downgrade():
    op.drop_index("ix_support_messages_sent", "support_messages", schema=S)
    op.drop_index("ix_support_messages_thread", "support_messages", schema=S)
    op.drop_table("support_messages", schema=S)
    op.drop_index("ix_support_threads_buyer", "support_threads", schema=S)
    op.execute(f"DELETE FROM {S}.support_threads WHERE source IN ('message', 'notice')")
    with op.batch_alter_table("support_threads", schema=S) as table:
        table.drop_column("unread")
        table.drop_column("last_message_at")
        table.drop_column("last_message_id")
        table.drop_column("buyer")
        table.alter_column("source_ref", type_=sa.String(60), existing_type=sa.String(120), existing_nullable=False)
