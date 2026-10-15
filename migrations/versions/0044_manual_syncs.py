"""Manual syncs (the Sync buttons): each request, its status, result and API calls used.

Revision ID: 0044
Revises: 0043
Create Date: 2026-10-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "manual_syncs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job", sa.String(40), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="queued"),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("requested_by_name", sa.String(320)),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("rows", sa.Integer()),
        sa.Column("api_calls", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.CheckConstraint("status IN ('queued','running','success','failed')", name="manual_sync_status_valid"),
    )
    op.create_index("ix_manual_syncs_job_requested", "manual_syncs", ["job", "requested_at"])


def downgrade():
    op.drop_index("ix_manual_syncs_job_requested", table_name="manual_syncs")
    op.drop_table("manual_syncs")
