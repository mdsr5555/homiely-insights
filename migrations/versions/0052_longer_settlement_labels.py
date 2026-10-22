"""Amazon settlement lines: room for Amazon's longer labels (transaction type, amount type and
description up to 255 characters, from 80 / 120). One longer label made production's settlement
sync fail on 19 October ("value too long for type character varying(80)"). Only widens.

Revision ID: 0052
Revises: 0051
Create Date: 2026-10-19
"""
import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade():
    for column in ("transaction_type", "amount_type", "amount_description"):
        op.alter_column("amazon_settlement_lines", column, type_=sa.String(255), existing_nullable=True)


def downgrade():
    # Back to the old sizes; a longer label is cut to fit.
    for column, size in (("transaction_type", 80), ("amount_type", 80), ("amount_description", 120)):
        op.alter_column("amazon_settlement_lines", column, type_=sa.String(size), existing_nullable=True,
                        postgresql_using=f"left({column}, {size})")
