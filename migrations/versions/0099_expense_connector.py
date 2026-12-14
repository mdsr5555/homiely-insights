"""The Expenses connector for Claude: its own OAuth apps, sign-in codes and token hashes.

Revision ID: 0099
Revises: 0098
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "expense_oauth_clients",
        sa.Column("client_id", sa.String(80), primary_key=True),
        sa.Column("client_name", sa.String(200)),
        sa.Column("info", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "expense_oauth_codes",
        sa.Column("code_hash", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("client_id", sa.String(80), sa.ForeignKey("expense_oauth_clients.client_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "expense_oauth_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("grant_id", sa.String(40), nullable=False),
        sa.Column("client_id", sa.String(80), sa.ForeignKey("expense_oauth_clients.client_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("scopes", sa.String(200), nullable=False),
        sa.Column("resource", sa.String(300)),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_expense_oauth_tokens_grant_id", "expense_oauth_tokens", ["grant_id"])


def downgrade():
    op.drop_index("ix_expense_oauth_tokens_grant_id", table_name="expense_oauth_tokens")
    op.drop_table("expense_oauth_tokens")
    op.drop_table("expense_oauth_codes")
    op.drop_table("expense_oauth_clients")
