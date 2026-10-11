"""HR for staff in any country: country, engagement type, pay currency, payment method, national
and tax IDs, international bank details (encrypted), each payslip's currency, a pay run's
exchange rates, and the tax-year start per country.

Additive only. Existing employees and payslips are UK and GBP.

Revision ID: 0039
Revises: 0038
Create Date: 2026-10-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

S = "hr"


def upgrade():
    with op.batch_alter_table("employees", schema=S) as table:
        table.add_column(sa.Column("national_id", sa.Text()))
        table.add_column(sa.Column("tax_id", sa.Text()))
        table.add_column(sa.Column("country", sa.String(2), nullable=False, server_default="GB"))
        table.add_column(sa.Column("engagement_type", sa.String(12), nullable=False, server_default="employee"))
        table.add_column(sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"))
        table.add_column(sa.Column("payment_method", sa.String(15), nullable=False, server_default="bank_transfer"))
        table.add_column(sa.Column("bank_name", sa.String(200)))
        table.add_column(sa.Column("iban", sa.Text()))
        table.add_column(sa.Column("swift_bic", sa.Text()))
    with op.batch_alter_table("payslips", schema=S) as table:
        table.add_column(sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"))
    with op.batch_alter_table("pay_runs", schema=S) as table:
        table.add_column(sa.Column("fx_rates", sa.Text()))
    op.create_table(
        "country_settings",
        sa.Column("country", sa.String(2), primary_key=True),
        sa.Column("tax_year_start_month", sa.Integer(), nullable=False),
        sa.Column("tax_year_start_day", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(320)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=S,
    )


def downgrade():
    op.drop_table("country_settings", schema=S)
    with op.batch_alter_table("pay_runs", schema=S) as table:
        table.drop_column("fx_rates")
    with op.batch_alter_table("payslips", schema=S) as table:
        table.drop_column("currency")
    with op.batch_alter_table("employees", schema=S) as table:
        for column in ("swift_bic", "iban", "bank_name", "payment_method", "currency", "engagement_type", "country",
                       "tax_id", "national_id"):
            table.drop_column(column)
