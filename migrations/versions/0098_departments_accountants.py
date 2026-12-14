"""Departments move to HR Management (renamed from expense_departments: one list for Expenses and
employees); HR Management → Accountants (for Expenses → Export); the columns Expenses → Export
remembers.

Revision ID: 0098
Revises: 0097
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None


def upgrade():
    op.rename_table("expense_departments", "departments")
    op.execute("ALTER SEQUENCE IF EXISTS expense_departments_id_seq RENAME TO departments_id_seq")
    op.create_table(
        "accountants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("firm", sa.String(200)),
        sa.Column("email", sa.String(320)),
        sa.Column("phone", sa.String(50)),
        sa.Column("notes", sa.Text()),
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "expense_export_columns",
        sa.Column("dataset", sa.String(40), primary_key=True),
        sa.Column("columns", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("expense_export_columns")
    op.drop_table("accountants")
    op.execute("ALTER SEQUENCE IF EXISTS departments_id_seq RENAME TO expense_departments_id_seq")
    op.rename_table("departments", "expense_departments")
