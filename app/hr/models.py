"""HR Management tables, all in the PostgreSQL schema "hr" (an attached database on SQLite).

Sensitive fields use EncryptedText: date of birth, national ID, tax ID, NI number, the bank
details (account holder, sort code, account number, IBAN, SWIFT/BIC) and the right-to-work
document reference. Files are encrypted on disk. Employees can work in any country
(app/hr/countries.py); the UK-only fields apply when the country is GB.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.hr.crypto import EncryptedText
from app.models import Base, User

SCHEMA = "hr"
CONTRACT_TYPES = {"full_time": "Full-time", "part_time": "Part-time", "fixed_term": "Fixed-term", "zero_hours": "Zero-hours"}
STATUSES = {"active": "Active", "leaver": "Leaver"}
PAY_FREQUENCIES = {"monthly": "Monthly", "weekly": "Weekly"}
PAY_TYPES = {"salary": "Annual salary", "hourly": "Hourly rate"}
STUDENT_LOANS = {"none": "None", "plan1": "Plan 1", "plan2": "Plan 2", "plan4": "Plan 4", "plan5": "Plan 5",
                 "postgrad": "Postgraduate"}
PENSION_OPTIONS = {"none": "No pension", "scheme": "Workplace pension"}  # "none" for everyone today
PENSION_RELIEF = {"relief_at_source": "Relief at source", "net_pay": "Net pay arrangement"}  # kept for the future
RTW_CHECKS = {"share_code": "Online check (share code)", "passport_uk": "UK/Irish passport", "passport_other": "Other passport",
              "brp": "Biometric residence permit", "birth_certificate": "Birth certificate + NI evidence",
              "idsp": "Digital identity check (IDSP)", "other": "Other"}
DOCUMENT_TYPES = {"contract": "Contract", "id": "ID", "right_to_work": "Right to work", "payroll": "Payroll", "other": "Other"}


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'leaver')", name="hr_employee_status_valid"),
        Index("ix_hr_employees_status", "status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_number: Mapped[str] = mapped_column(String(20), unique=True)  # EMP-0001
    # Personal
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    preferred_name: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(Text)
    date_of_birth_enc: Mapped[str | None] = mapped_column("date_of_birth", EncryptedText)
    emergency_name: Mapped[str | None] = mapped_column(String(200))
    emergency_relation: Mapped[str | None] = mapped_column(String(100))
    emergency_phone: Mapped[str | None] = mapped_column(String(50))
    national_id: Mapped[str | None] = mapped_column(EncryptedText)  # e.g. a CNIC
    tax_id: Mapped[str | None] = mapped_column(EncryptedText)  # e.g. an NTN
    # Employment
    country: Mapped[str] = mapped_column(String(2), default="GB", server_default="GB")
    engagement_type: Mapped[str] = mapped_column(String(12), default="employee", server_default="employee")
    job_title: Mapped[str | None] = mapped_column(String(200))
    department: Mapped[str | None] = mapped_column(String(100))
    line_manager_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.employees.id", ondelete="SET NULL"))
    start_date: Mapped[dt.date | None] = mapped_column(Date)
    probation_end: Mapped[dt.date | None] = mapped_column(Date)
    end_date: Mapped[dt.date | None] = mapped_column(Date)
    leaving_reason: Mapped[str | None] = mapped_column(Text)
    contract_type: Mapped[str | None] = mapped_column(String(20))
    hours_per_week: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    work_location: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    archived_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Pay
    currency: Mapped[str] = mapped_column(String(3), default="GBP", server_default="GBP")
    payment_method: Mapped[str] = mapped_column(String(15), default="bank_transfer", server_default="bank_transfer")
    bank_name: Mapped[str | None] = mapped_column(String(200))
    iban: Mapped[str | None] = mapped_column(EncryptedText)  # account number or IBAN (outside the UK)
    swift_bic: Mapped[str | None] = mapped_column(EncryptedText)
    pay_type: Mapped[str] = mapped_column(String(10), default="salary", server_default="salary")
    annual_salary: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    hourly_rate: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    pay_frequency: Mapped[str] = mapped_column(String(10), default="monthly", server_default="monthly")
    tax_code: Mapped[str | None] = mapped_column(String(20))
    ni_number: Mapped[str | None] = mapped_column(EncryptedText)
    ni_category: Mapped[str | None] = mapped_column(String(2))
    student_loan: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    pension: Mapped[str] = mapped_column(String(10), default="none", server_default="none")  # PENSION_OPTIONS
    pension_scheme: Mapped[str | None] = mapped_column(String(200))
    pension_employee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    pension_employer_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    pension_relief: Mapped[str] = mapped_column(String(20), default="relief_at_source", server_default="relief_at_source")
    bank_account_name: Mapped[str | None] = mapped_column(EncryptedText)
    sort_code: Mapped[str | None] = mapped_column(EncryptedText)
    account_number: Mapped[str | None] = mapped_column(EncryptedText)
    # Right to work
    rtw_check_type: Mapped[str | None] = mapped_column(String(30))
    rtw_check_date: Mapped[dt.date | None] = mapped_column(Date)
    rtw_document_ref: Mapped[str | None] = mapped_column(EncryptedText)
    rtw_expiry: Mapped[dt.date | None] = mapped_column(Date)
    rtw_follow_up_due: Mapped[dt.date | None] = mapped_column(Date)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    line_manager: Mapped["Employee | None"] = relationship(remote_side=[id])
    user: Mapped[User | None] = relationship()
    documents: Mapped[list["EmployeeDocument"]] = relationship(back_populates="employee", cascade="all, delete-orphan",
                                                               order_by="EmployeeDocument.uploaded_at.desc()")

    @property
    def date_of_birth(self) -> dt.date | None:
        return dt.date.fromisoformat(self.date_of_birth_enc) if self.date_of_birth_enc else None

    @date_of_birth.setter
    def date_of_birth(self, value: dt.date | None) -> None:
        self.date_of_birth_enc = value.isoformat() if value else None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def display_name(self) -> str:
        return f"{self.preferred_name or self.first_name} {self.last_name}".strip()

    @property
    def has_pension(self) -> bool:
        return self.pension == "scheme"

    @property
    def is_uk(self) -> bool:
        return (self.country or "GB") == "GB"

    @property
    def contract_label(self) -> str:
        return CONTRACT_TYPES.get(self.contract_type or "", "")


class EmployeeDocument(Base):
    __tablename__ = "employee_documents"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.employees.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    document_date: Mapped[dt.date | None] = mapped_column(Date)
    filename: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(80))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[str | None] = mapped_column(String(320))
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    employee: Mapped[Employee] = relationship(back_populates="documents")


class AccessLog(Base):
    """Every view and change of HR records: who, when, what (never the sensitive values)."""
    __tablename__ = "access_log"
    __table_args__ = (Index("ix_hr_access_employee", "employee_id", "at"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str] = mapped_column(String(320))
    employee_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.employees.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(40))  # view, create, update, reveal, archive, download…
    detail: Mapped[str | None] = mapped_column(Text)


class PayRun(Base):
    __tablename__ = "pay_runs"
    __table_args__ = (UniqueConstraint("frequency", "period_start", name="uq_hr_pay_run_period"),
                      CheckConstraint("status IN ('draft', 'approved')", name="hr_pay_run_status_valid"),
                      {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(60))  # October 2026, or Week 12 2026-27
    frequency: Mapped[str] = mapped_column(String(10))
    period_start: Mapped[dt.date] = mapped_column(Date)
    period_end: Mapped[dt.date] = mapped_column(Date)
    payment_date: Mapped[dt.date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    # For the summary's GBP equivalent: {"PKR": "355.20"} means 1 GBP = 355.20 PKR for this run.
    fx_rates: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    approved_by: Mapped[str | None] = mapped_column(String(320))
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    payslips: Mapped[list["Payslip"]] = relationship(back_populates="pay_run", cascade="all, delete-orphan",
                                                     order_by="Payslip.id")


class Payslip(Base):
    __tablename__ = "payslips"
    __table_args__ = (CheckConstraint("status IN ('draft', 'locked')", name="hr_payslip_status_valid"),
                      CheckConstraint("kind IN ('regular', 'adjustment')", name="hr_payslip_kind_valid"),
                      Index("ix_hr_payslips_employee", "employee_id"),
                      {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(primary_key=True)
    pay_run_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.pay_runs.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.employees.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(12), default="regular", server_default="regular")
    adjusts_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.payslips.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")
    currency: Mapped[str] = mapped_column(String(3), default="GBP", server_default="GBP")  # the employee's, when made
    tax_code: Mapped[str | None] = mapped_column(String(20))
    ni_category: Mapped[str | None] = mapped_column(String(2))
    expected_net: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # from the payroll software, to cross-check
    notes: Mapped[str | None] = mapped_column(Text)
    # Fixed when locked (the lines are locked too), for the record.
    gross: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    deductions: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    net: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    locked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(320))
    emailed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    emailed_to: Mapped[str | None] = mapped_column(String(320))
    emailed_protected: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    pay_run: Mapped[PayRun] = relationship(back_populates="payslips")
    employee: Mapped[Employee] = relationship()
    adjusts: Mapped["Payslip | None"] = relationship(remote_side=[id])
    lines: Mapped[list["PayslipLine"]] = relationship(back_populates="payslip", cascade="all, delete-orphan",
                                                      order_by="PayslipLine.position")

    @property
    def locked(self) -> bool:
        return self.status == "locked"


class PayslipLine(Base):
    __tablename__ = "payslip_lines"
    __table_args__ = (CheckConstraint("section IN ('earning', 'deduction', 'employer')", name="hr_line_section_valid"),
                      {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(primary_key=True)
    payslip_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.payslips.id", ondelete="CASCADE"), index=True)
    section: Mapped[str] = mapped_column(String(10))
    code: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    payslip: Mapped[Payslip] = relationship(back_populates="lines")


class CountrySetting(Base):
    """A country's tax-year start, when it differs from app/hr/countries.py (Payroll page)."""
    __tablename__ = "country_settings"
    __table_args__ = ({"schema": SCHEMA},)

    country: Mapped[str] = mapped_column(String(2), primary_key=True)
    tax_year_start_month: Mapped[int] = mapped_column(Integer)
    tax_year_start_day: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[str | None] = mapped_column(String(320))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class LetterTemplate(Base):
    """A version of an employer letter's wording (Templates → HR letters)."""
    __tablename__ = "letter_templates"
    __table_args__ = (UniqueConstraint("key", "version", name="uq_hr_letter_template_version"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(30))
    version: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    salary_sentence: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Letter(Base):
    """An issued letter: its reference, what was chosen, and the PDF and Word files (encrypted)."""
    __tablename__ = "letters"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(20), unique=True)  # HR-LTR-2026-0001
    employee_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.employees.id", ondelete="CASCADE"), index=True)
    template_key: Mapped[str] = mapped_column(String(30))
    template_version: Mapped[int] = mapped_column(Integer)
    include_salary: Mapped[bool] = mapped_column(Boolean, default=False)
    addressee: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[str | None] = mapped_column(String(300))
    pdf_name: Mapped[str] = mapped_column(String(80))
    docx_name: Mapped[str] = mapped_column(String(80))
    issued_by: Mapped[str | None] = mapped_column(String(320))
    issued_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    employee: Mapped[Employee] = relationship()
