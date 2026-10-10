"""HR Management, phase 1: the "hr" schema with employees, documents, the access log, payroll
(runs, payslips, lines) and employer letters (templates and issued letters).

Additive only (a new schema and new tables). Sensitive columns hold ciphertext (app/hr/crypto.py).
"""
from alembic import op
import sqlalchemy as sa

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

S = "hr"


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE SCHEMA IF NOT EXISTS hr")
    op.create_table(
        "employees",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_number", sa.String(20), nullable=False, unique=True),
        sa.Column("first_name", sa.String(100), nullable=False),
        sa.Column("last_name", sa.String(100), nullable=False),
        sa.Column("preferred_name", sa.String(100)),
        sa.Column("email", sa.String(320)),
        sa.Column("phone", sa.String(50)),
        sa.Column("address", sa.Text()),
        sa.Column("date_of_birth", sa.Text()),
        sa.Column("emergency_name", sa.String(200)),
        sa.Column("emergency_relation", sa.String(100)),
        sa.Column("emergency_phone", sa.String(50)),
        sa.Column("job_title", sa.String(200)),
        sa.Column("department", sa.String(100)),
        sa.Column("line_manager_id", sa.Integer(), sa.ForeignKey("hr.employees.id", ondelete="SET NULL")),
        sa.Column("start_date", sa.Date()),
        sa.Column("probation_end", sa.Date()),
        sa.Column("end_date", sa.Date()),
        sa.Column("leaving_reason", sa.Text()),
        sa.Column("contract_type", sa.String(20)),
        sa.Column("hours_per_week", sa.Numeric(6, 2)),
        sa.Column("work_location", sa.String(200)),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("pay_type", sa.String(10), nullable=False, server_default="salary"),
        sa.Column("annual_salary", sa.Numeric(12, 2)),
        sa.Column("hourly_rate", sa.Numeric(10, 4)),
        sa.Column("pay_frequency", sa.String(10), nullable=False, server_default="monthly"),
        sa.Column("tax_code", sa.String(20)),
        sa.Column("ni_number", sa.Text()),
        sa.Column("ni_category", sa.String(2)),
        sa.Column("student_loan", sa.String(10), nullable=False, server_default="none"),
        sa.Column("pension_scheme", sa.String(200)),
        sa.Column("pension_employee_pct", sa.Numeric(5, 2)),
        sa.Column("pension_employer_pct", sa.Numeric(5, 2)),
        sa.Column("pension_relief", sa.String(20), nullable=False, server_default="relief_at_source"),
        sa.Column("bank_account_name", sa.Text()),
        sa.Column("sort_code", sa.Text()),
        sa.Column("account_number", sa.Text()),
        sa.Column("rtw_check_type", sa.String(30)),
        sa.Column("rtw_check_date", sa.Date()),
        sa.Column("rtw_document_ref", sa.Text()),
        sa.Column("rtw_expiry", sa.Date()),
        sa.Column("rtw_follow_up_due", sa.Date()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('active', 'leaver')", name="hr_employee_status_valid"),
        schema=S,
    )
    op.create_index("ix_hr_employees_status", "employees", ["status"], schema=S)
    op.create_table(
        "employee_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("hr.employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("document_date", sa.Date()),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("stored_name", sa.String(80), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.String(320)),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema=S,
    )
    op.create_index("ix_hr_employee_documents_employee_id", "employee_documents", ["employee_id"], schema=S)
    op.create_table(
        "access_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("user_name", sa.String(320), nullable=False),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("hr.employees.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("detail", sa.Text()),
        schema=S,
    )
    op.create_index("ix_hr_access_employee", "access_log", ["employee_id", "at"], schema=S)
    op.create_table(
        "pay_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("frequency", sa.String(10), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.String(320)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("approved_by", sa.String(320)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("frequency", "period_start", name="uq_hr_pay_run_period"),
        sa.CheckConstraint("status IN ('draft', 'approved')", name="hr_pay_run_status_valid"),
        schema=S,
    )
    op.create_table(
        "payslips",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pay_run_id", sa.Integer(), sa.ForeignKey("hr.pay_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("hr.employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False, server_default="regular"),
        sa.Column("adjusts_id", sa.Integer(), sa.ForeignKey("hr.payslips.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(10), nullable=False, server_default="draft"),
        sa.Column("tax_code", sa.String(20)),
        sa.Column("ni_category", sa.String(2)),
        sa.Column("expected_net", sa.Numeric(12, 2)),
        sa.Column("notes", sa.Text()),
        sa.Column("gross", sa.Numeric(12, 2)),
        sa.Column("deductions", sa.Numeric(12, 2)),
        sa.Column("net", sa.Numeric(12, 2)),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("locked_by", sa.String(320)),
        sa.Column("emailed_at", sa.DateTime(timezone=True)),
        sa.Column("emailed_to", sa.String(320)),
        sa.Column("emailed_protected", sa.Boolean()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('draft', 'locked')", name="hr_payslip_status_valid"),
        sa.CheckConstraint("kind IN ('regular', 'adjustment')", name="hr_payslip_kind_valid"),
        schema=S,
    )
    op.create_index("ix_hr_payslips_pay_run_id", "payslips", ["pay_run_id"], schema=S)
    op.create_index("ix_hr_payslips_employee", "payslips", ["employee_id"], schema=S)
    op.create_table(
        "payslip_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("payslip_id", sa.Integer(), sa.ForeignKey("hr.payslips.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section", sa.String(10), nullable=False),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("section IN ('earning', 'deduction', 'employer')", name="hr_line_section_valid"),
        schema=S,
    )
    op.create_index("ix_hr_payslip_lines_payslip_id", "payslip_lines", ["payslip_id"], schema=S)
    op.create_table(
        "letter_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(30), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("salary_sentence", sa.Text()),
        sa.Column("created_by", sa.String(320)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("key", "version", name="uq_hr_letter_template_version"),
        schema=S,
    )
    op.create_table(
        "letters",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference", sa.String(20), nullable=False, unique=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("hr.employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("template_key", sa.String(30), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("include_salary", sa.Boolean(), nullable=False),
        sa.Column("addressee", sa.Text()),
        sa.Column("purpose", sa.String(300)),
        sa.Column("pdf_name", sa.String(80), nullable=False),
        sa.Column("docx_name", sa.String(80), nullable=False),
        sa.Column("issued_by", sa.String(320)),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema=S,
    )
    op.create_index("ix_hr_letters_employee_id", "letters", ["employee_id"], schema=S)


def downgrade():
    for table in ("letters", "letter_templates", "payslip_lines", "payslips", "pay_runs", "access_log",
                  "employee_documents", "employees"):
        op.drop_table(table, schema=S)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP SCHEMA IF EXISTS hr")
