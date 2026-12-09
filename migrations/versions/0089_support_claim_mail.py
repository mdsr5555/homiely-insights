"""Support → Carrier claims: what the carriers' emails say.

support_carrier_claims gets the date the carrier says it will answer by, the latest update from
the carrier (a date and one line: never a name or address), and an outcome a carrier's email
suggests (paid or rejected, with the amount) for a person to confirm.
support_claim_mails remembers which emails were read (a hash of the email's Message-ID only, and
the claim it was about), so each is read once. No email's content is kept.

Revision ID: 0089
Revises: 0088
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None

S = "support"


def upgrade():
    with op.batch_alter_table("support_carrier_claims", schema=S) as table:
        table.add_column(sa.Column("carrier_due_on", sa.Date(), nullable=True))
        table.add_column(sa.Column("carrier_update", sa.String(300), nullable=True))
        table.add_column(sa.Column("carrier_update_on", sa.Date(), nullable=True))
        table.add_column(sa.Column("suggested_status", sa.String(20), nullable=True))
        table.add_column(sa.Column("suggested_amount", sa.Numeric(10, 2), nullable=True))
        table.add_column(sa.Column("suggested_note", sa.String(300), nullable=True))
    op.create_table(
        "support_claim_mails",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("message_hash", sa.String(64), nullable=False),
        sa.Column("carrier", sa.String(20), nullable=False),
        sa.Column("claim_id", sa.Integer(), sa.ForeignKey(f"{S}.support_carrier_claims.id", ondelete="SET NULL"), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=True),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("message_hash", name="uq_support_claim_mail"),
        schema=S,
    )


def downgrade():
    op.drop_table("support_claim_mails", schema=S)
    with op.batch_alter_table("support_carrier_claims", schema=S) as table:
        for name in ("suggested_note", "suggested_amount", "suggested_status", "carrier_update_on", "carrier_update",
                     "carrier_due_on"):
            table.drop_column(name)
