"""Support: how urgent each suggestion says a conversation is.

support_proposals.priority: urgent (a problem: a reply needed soon), normal (a reply needed) or
none (nothing to do: a thank-you or an FYI; such a conversation moves to Done by itself after 7
days without a new message). Older suggestions have none set (NULL: treated as needing a reply).

Revision ID: 0088
Revises: 0087
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    with op.batch_alter_table("support_proposals", schema=S) as table:
        table.add_column(sa.Column("priority", sa.String(10), nullable=True))


def downgrade():
    with op.batch_alter_table("support_proposals", schema=S) as table:
        table.drop_column("priority")
