"""Support, step 1: the "support" schema with Carrier claims (support_carrier_claims) and each
claim's history (support_carrier_claim_events).

Additive only (a new schema and new tables). References only: no buyer personal data.

Revision ID: 0083
Revises: 0082
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE SCHEMA IF NOT EXISTS support")
    op.create_table(
        "support_carrier_claims",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("carrier", sa.String(20), nullable=False),
        sa.Column("carrier_name", sa.String(100)),
        sa.Column("tracking_number", sa.String(60), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("order_id", sa.String(100)),
        sa.Column("order_url", sa.String(500)),
        sa.Column("sku", sa.String(100)),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("claim_reference", sa.String(100)),
        sa.Column("item_value", sa.Numeric(10, 2)),
        sa.Column("amount_claimed", sa.Numeric(10, 2)),
        sa.Column("amount_paid", sa.Numeric(10, 2)),
        sa.Column("shipped_on", sa.Date()),
        sa.Column("submitted_on", sa.Date()),
        sa.Column("follow_up_on", sa.Date()),
        sa.Column("resolved_on", sa.Date()),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("carrier IN ('evri', 'royal_mail', 'yodel', 'other')", name="support_claim_carrier_valid"),
        sa.CheckConstraint("platform IN ('ebay', 'amazon', 'tiktok', 'website', 'temu', 'other')",
                           name="support_claim_platform_valid"),
        sa.CheckConstraint("status IN ('not_started', 'submitted', 'waiting', 'info_requested', 'approved', 'paid', 'rejected')",
                           name="support_claim_status_valid"),
        schema=S,
    )
    op.create_index("ix_support_claims_carrier_status", "support_carrier_claims", ["carrier", "status"], schema=S)
    op.create_index("ix_support_claims_tracking", "support_carrier_claims", ["tracking_number"], schema=S)
    op.create_table(
        "support_carrier_claim_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("claim_id", sa.Integer(), sa.ForeignKey("support.support_carrier_claims.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20)),
        sa.Column("note", sa.Text()),
        schema=S,
    )
    op.create_index("ix_support_claim_events_claim", "support_carrier_claim_events", ["claim_id"], schema=S)


def downgrade():
    op.drop_table("support_carrier_claim_events", schema=S)
    op.drop_table("support_carrier_claims", schema=S)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP SCHEMA IF EXISTS support")
