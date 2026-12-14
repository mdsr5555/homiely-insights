"""Expenses tables (public schema, expense_*). Amounts keep the currency they were paid in.
Nothing is deleted: rows are archived; a payment or repayment line can be removed (logged)."""
import datetime as dt
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base

CURRENCIES = ("GBP", "EUR", "USD", "PKR", "INR", "CNY")
SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "PKR": "Rs ", "INR": "₹", "CNY": "¥"}
PERIODS = {"monthly": "Monthly", "quarterly": "Quarterly", "yearly": "Yearly"}
PER_MONTH = {"monthly": Decimal(1), "quarterly": Decimal(1) / 3, "yearly": Decimal(1) / 12}
SOURCES = {"amazon": "Amazon", "ebay": "eBay", "other": "Other"}
CARD_KINDS = {"business": "Business card", "personal": "Personal card (used for the business)"}
LENDER_KINDS = {"person": "A person", "company": "A company"}
RATE_UNITS = {"hour": "per hour", "day": "per day", "month": "per month", "project": "per project"}
DEFAULT_DEPARTMENTS = ("Advertising", "Sourcing & product hunting", "Graphic design", "General & operations")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class _Stamped:
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, server_default=func.now())


class ExpenseDepartment(Base):
    __tablename__ = "expense_departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ExpenseCard(_Stamped, Base):
    __tablename__ = "expense_cards"
    id: Mapped[int] = mapped_column(primary_key=True)
    lender: Mapped[str] = mapped_column(String(100))
    last4: Mapped[str] = mapped_column(String(4))
    kind: Mapped[str] = mapped_column(String(10), default="business")
    holder: Mapped[str | None] = mapped_column(String(100))
    credit_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    promotion: Mapped[str | None] = mapped_column(String(200))
    promotion_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    promotion_start: Mapped[dt.date | None] = mapped_column(Date)
    promotion_end: Mapped[dt.date | None] = mapped_column(Date)

    @property
    def label(self) -> str:
        return f"{self.lender} ···· {self.last4}"


class ExpenseSubscription(_Stamped, Base):
    __tablename__ = "expense_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str | None] = mapped_column(String(200))
    purpose: Mapped[str | None] = mapped_column(String(300))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("expense_departments.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    period: Mapped[str] = mapped_column(String(10), default="monthly")
    start_date: Mapped[dt.date | None] = mapped_column(Date)
    renewal_date: Mapped[dt.date | None] = mapped_column(Date)
    cancelled_date: Mapped[dt.date | None] = mapped_column(Date)
    card_id: Mapped[int | None] = mapped_column(ForeignKey("expense_cards.id"))
    department: Mapped[ExpenseDepartment | None] = relationship()
    card: Mapped[ExpenseCard | None] = relationship()


class ExpensePurchase(_Stamped, Base):
    __tablename__ = "expense_purchases"
    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(10), default="amazon")
    seller: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(300))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    vat: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    department_id: Mapped[int | None] = mapped_column(ForeignKey("expense_departments.id"))
    card_id: Mapped[int | None] = mapped_column(ForeignKey("expense_cards.id"))
    reference: Mapped[str | None] = mapped_column(String(100))
    file_name: Mapped[str | None] = mapped_column(String(255))
    stored_name: Mapped[str | None] = mapped_column(String(100))
    department: Mapped[ExpenseDepartment | None] = relationship()
    card: Mapped[ExpenseCard | None] = relationship()


class ExpenseContractor(_Stamped, Base):
    __tablename__ = "expense_contractors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str | None] = mapped_column(String(100))
    work: Mapped[str | None] = mapped_column(String(300))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("expense_departments.id"))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    rate_unit: Mapped[str | None] = mapped_column(String(10))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    email: Mapped[str | None] = mapped_column(String(200))
    start_date: Mapped[dt.date | None] = mapped_column(Date)
    end_date: Mapped[dt.date | None] = mapped_column(Date)
    department: Mapped[ExpenseDepartment | None] = relationship()
    payments: Mapped[list["ExpenseContractorPayment"]] = relationship(
        back_populates="contractor", order_by="ExpenseContractorPayment.date.desc(), ExpenseContractorPayment.id.desc()")


class ExpenseContractorPayment(Base):
    __tablename__ = "expense_contractor_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("expense_contractors.id"), index=True)
    date: Mapped[dt.date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    reference: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(String(255))
    stored_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, server_default=func.now())
    contractor: Mapped[ExpenseContractor] = relationship(back_populates="payments")


class ExpenseLoan(_Stamped, Base):
    __tablename__ = "expense_loans"
    id: Mapped[int] = mapped_column(primary_key=True)
    lender: Mapped[str] = mapped_column(String(200))
    lender_kind: Mapped[str] = mapped_column(String(10), default="person")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    received_date: Mapped[dt.date] = mapped_column(Date)
    due_date: Mapped[dt.date | None] = mapped_column(Date)
    terms: Mapped[str | None] = mapped_column(String(300))
    repayments: Mapped[list["ExpenseLoanRepayment"]] = relationship(
        back_populates="loan", order_by="ExpenseLoanRepayment.date.desc(), ExpenseLoanRepayment.id.desc()")

    @property
    def repaid(self) -> Decimal:
        return sum((r.amount for r in self.repayments), Decimal(0))

    @property
    def outstanding(self) -> Decimal:
        return max(Decimal(self.amount) - self.repaid, Decimal(0))

    @property
    def status(self) -> str:
        return "Repaid" if self.outstanding == 0 else ("Part repaid" if self.repayments else "Open")


class ExpenseLoanRepayment(Base):
    __tablename__ = "expense_loan_repayments"
    id: Mapped[int] = mapped_column(primary_key=True)
    loan_id: Mapped[int] = mapped_column(ForeignKey("expense_loans.id"), index=True)
    date: Mapped[dt.date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, server_default=func.now())
    loan: Mapped[ExpenseLoan] = relationship(back_populates="repayments")


class ExpenseLog(Base):
    """Who added, changed, archived or removed what in Expenses."""
    __tablename__ = "expense_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    who: Mapped[str] = mapped_column(String(320))
    action: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(20))
    item_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str | None] = mapped_column(Text)
