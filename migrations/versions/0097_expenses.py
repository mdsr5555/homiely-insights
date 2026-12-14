"""Reports → Expenses: departments, credit cards, subscriptions and memberships, purchases,
contractors and their payments, loans and repayments, and a log. No card numbers beyond the last 4.

Revision ID: 0097
Revises: 0096
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None

DEPARTMENTS = ("Advertising", "Sourcing & product hunting", "Graphic design", "General & operations")


def _stamped():
    return [sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("notes", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())]


def upgrade():
    departments = op.create_table(
        "expense_departments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )
    op.bulk_insert(departments, [{"name": name, "active": True, "position": i} for i, name in enumerate(DEPARTMENTS)])
    op.create_table(
        "expense_cards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("lender", sa.String(100), nullable=False),
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("holder", sa.String(100)),
        sa.Column("credit_limit", sa.Numeric(12, 2)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("promotion", sa.String(200)),
        sa.Column("promotion_rate", sa.Numeric(6, 2)),
        sa.Column("promotion_start", sa.Date()),
        sa.Column("promotion_end", sa.Date()),
        *_stamped(),
    )
    op.create_table(
        "expense_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("provider", sa.String(200)),
        sa.Column("purpose", sa.String(300)),
        sa.Column("department_id", sa.Integer(), sa.ForeignKey("expense_departments.id")),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("period", sa.String(10), nullable=False),
        sa.Column("start_date", sa.Date()),
        sa.Column("renewal_date", sa.Date()),
        sa.Column("cancelled_date", sa.Date()),
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("expense_cards.id")),
        *_stamped(),
    )
    op.create_table(
        "expense_purchases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("seller", sa.String(200)),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("vat", sa.Numeric(12, 2)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("department_id", sa.Integer(), sa.ForeignKey("expense_departments.id")),
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("expense_cards.id")),
        sa.Column("reference", sa.String(100)),
        sa.Column("file_name", sa.String(255)),
        sa.Column("stored_name", sa.String(100)),
        *_stamped(),
    )
    op.create_table(
        "expense_contractors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("country", sa.String(100)),
        sa.Column("work", sa.String(300)),
        sa.Column("department_id", sa.Integer(), sa.ForeignKey("expense_departments.id")),
        sa.Column("rate", sa.Numeric(12, 2)),
        sa.Column("rate_unit", sa.String(10)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("email", sa.String(200)),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date()),
        *_stamped(),
    )
    op.create_table(
        "expense_contractor_payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("contractor_id", sa.Integer(), sa.ForeignKey("expense_contractors.id"), nullable=False, index=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("reference", sa.String(100)),
        sa.Column("notes", sa.Text()),
        sa.Column("file_name", sa.String(255)),
        sa.Column("stored_name", sa.String(100)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "expense_loans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("lender", sa.String(200), nullable=False),
        sa.Column("lender_kind", sa.String(10), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date()),
        sa.Column("terms", sa.String(300)),
        *_stamped(),
    )
    op.create_table(
        "expense_loan_repayments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("loan_id", sa.Integer(), sa.ForeignKey("expense_loans.id"), nullable=False, index=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "expense_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("who", sa.String(320), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("item_id", sa.Integer()),
        sa.Column("detail", sa.Text()),
    )


def downgrade():
    for table in ("expense_log", "expense_loan_repayments", "expense_loans", "expense_contractor_payments", "expense_contractors",
                  "expense_purchases", "expense_subscriptions", "expense_cards", "expense_departments"):
        op.drop_table(table)
