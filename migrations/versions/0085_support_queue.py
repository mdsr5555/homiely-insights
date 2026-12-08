"""Support, step 3: the eBay queue at Level 0. Threads (one per open eBay inquiry or case,
references only), the assistant's suggestions, the owner's decisions and every Claude call
(tokens and cost, for the monthly cap). No buyer personal data in any of them.

Revision ID: 0085
Revises: 0084
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    op.create_table(
        "support_threads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("source_ref", sa.String(60), nullable=False),
        sa.Column("order_ref", sa.String(100)),
        sa.Column("item_ref", sa.String(40)),
        sa.Column("sku", sa.String(200)),
        sa.Column("title", sa.String(500)),
        sa.Column("ebay_status", sa.String(60)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True)),
        sa.Column("respond_by", sa.DateTime(timezone=True)),
        sa.Column("tracking_number", sa.String(60)),
        sa.Column("carrier", sa.String(40)),
        sa.Column("shipped_on", sa.Date()),
        sa.Column("tracking_checked_at", sa.DateTime(timezone=True)),
        sa.Column("facts_hash", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("channel", "source_ref", name="uq_support_thread_source"),
        schema=S,
    )
    op.create_index("ix_support_threads_status", "support_threads", ["status"], schema=S)
    op.create_table(
        "support_proposals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("thread_id", sa.Integer(), sa.ForeignKey(f"{S}.support_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("case_type", sa.String(40), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("draft_reply", sa.Text()),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("action_detail", sa.Text()),
        sa.Column("confidence", sa.String(10), nullable=False),
        sa.Column("needs_human", sa.Boolean(), nullable=False),
        sa.Column("human_reason", sa.Text()),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=S,
    )
    op.create_index("ix_support_proposals_thread", "support_proposals", ["thread_id"], schema=S)
    op.create_table(
        "support_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("thread_id", sa.Integer(), sa.ForeignKey(f"{S}.support_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("proposal_id", sa.Integer(), sa.ForeignKey(f"{S}.support_proposals.id", ondelete="SET NULL")),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=S,
    )
    op.create_index("ix_support_reviews_thread", "support_reviews", ["thread_id"], schema=S)
    op.create_table(
        "support_ai_calls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("thread_id", sa.Integer(), sa.ForeignKey(f"{S}.support_threads.id", ondelete="SET NULL")),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 5), nullable=False),
        sa.Column("error", sa.String(200)),
        schema=S,
    )
    op.create_index("ix_support_ai_calls_at", "support_ai_calls", ["at"], schema=S)


def downgrade():
    for t in ("support_ai_calls", "support_reviews", "support_proposals", "support_threads"):
        op.drop_table(t, schema=S)
