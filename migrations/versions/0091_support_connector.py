"""Support → the Claude connector for Carrier claims (app/support/connector): OAuth tables.

support_oauth_clients: the apps that registered to connect (Claude), by redirect address.
support_oauth_codes: sign-ins waiting for a super admin's approval and their one-time codes, for
a few minutes (hashes only).
support_oauth_tokens: access and refresh tokens (hashes only), grouped by approval so revoking
one removes them all. No buyer data in any of them.

Revision ID: 0091
Revises: 0090
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    op.create_table(
        "support_oauth_clients",
        sa.Column("client_id", sa.String(80), primary_key=True),
        sa.Column("client_name", sa.String(200), nullable=True),
        sa.Column("info", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=S,
    )
    op.create_table(
        "support_oauth_codes",
        sa.Column("code_hash", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("client_id", sa.String(80), sa.ForeignKey(f"{S}.support_oauth_clients.client_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        schema=S,
    )
    op.create_table(
        "support_oauth_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("grant_id", sa.String(40), nullable=False),
        sa.Column("client_id", sa.String(80), sa.ForeignKey(f"{S}.support_oauth_clients.client_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("scopes", sa.String(200), nullable=False),
        sa.Column("resource", sa.String(300), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=S,
    )
    op.create_index("ix_support_oauth_tokens_grant", "support_oauth_tokens", ["grant_id"], schema=S)


def downgrade():
    op.drop_index("ix_support_oauth_tokens_grant", table_name="support_oauth_tokens", schema=S)
    op.drop_table("support_oauth_tokens", schema=S)
    op.drop_table("support_oauth_codes", schema=S)
    op.drop_table("support_oauth_clients", schema=S)
