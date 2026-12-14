"""Expenses → Export: any of the tabs at once, for chosen dates and columns, as CSV (one file per
table) or one PDF, with the receipts and invoices if wanted; downloaded or emailed to an
accountant (HR Management → Accountants).

Private columns (Loans' internal notes, repayment notes) are never emailed, whatever is ticked.
Amounts are plain numbers with their currency in its own column. Every export is logged."""
import csv
import datetime as dt
import io
import json
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.expenses import service
from app.expenses.models import (ExpenseCard, ExpenseContractorPayment, ExpenseExportColumns, ExpenseLoan,
                                 ExpenseLoanRepayment, ExpensePurchase, ExpenseSubscription)
from app.expenses.service import KINDS, ExpenseError, Field, totals_text
from app.services import dates

MAX_EMAIL_BYTES = 20 * 1024 * 1024
FORMATS = {"csv": "CSV (a spreadsheet file per table)", "pdf": "PDF (one document)"}


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    get: Callable  # item -> str
    default: bool = True
    private: bool = False  # never emailed
    amount: bool = False  # totalled per currency in the PDF


@dataclass(frozen=True)
class Dataset:
    key: str
    title: str
    kind: str  # the tab whose view permission it needs
    columns: tuple[Column, ...]
    rows: Callable  # (db, start, end) -> list
    dated: str  # how the dates choose the rows, as the page says it
    files: str | None = None  # "purchases" or "contractors": the item has file_name / stored_name

    def column(self, key: str) -> Column | None:
        return next((c for c in self.columns if c.key == key), None)


def _plain(value) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, (dt.date, dt.datetime)):
        return dates.fmt(value)
    return str(value)


def _field_column(kind_key: str, f: Field, private: bool = False) -> Column:
    kind = KINDS[kind_key]
    if f.type in ("money", "number"):
        def get(item, f=f):
            return _plain(getattr(item, f.name))
    else:
        def get(item, f=f):
            return service.show(kind, f, item)
    return Column(f.name, f.label, get, default=f.type != "textarea" and not private, private=private,
                  amount=f.name == "amount")


def _fields(kind_key: str, private_notes: bool = False) -> tuple[Column, ...]:
    return tuple(_field_column(kind_key, f, private=private_notes and f.name == "notes") for f in KINDS[kind_key].fields)


def _file(item) -> str:
    return item.file_name or ""


def _subscriptions(db: Session, start: dt.date, end: dt.date) -> list:
    """Every subscription running at some point in the period."""
    return list(db.scalars(select(ExpenseSubscription).where(
        ExpenseSubscription.archived.is_(False),
        or_(ExpenseSubscription.start_date.is_(None), ExpenseSubscription.start_date <= end),
        or_(ExpenseSubscription.cancelled_date.is_(None), ExpenseSubscription.cancelled_date >= start),
    ).order_by(ExpenseSubscription.name)))


def _purchases(db: Session, start: dt.date, end: dt.date) -> list:
    return list(db.scalars(select(ExpensePurchase).where(
        ExpensePurchase.archived.is_(False), ExpensePurchase.date >= start, ExpensePurchase.date <= end,
    ).order_by(ExpensePurchase.date, ExpensePurchase.id)))


def _payments(db: Session, start: dt.date, end: dt.date) -> list:
    return list(db.scalars(select(ExpenseContractorPayment).where(
        ExpenseContractorPayment.date >= start, ExpenseContractorPayment.date <= end,
    ).order_by(ExpenseContractorPayment.date, ExpenseContractorPayment.id)))


def _loans(db: Session, start: dt.date, end: dt.date) -> list:
    """Loans received by the end of the period (repaid ones too, if repaid during or after it)."""
    loans = db.scalars(select(ExpenseLoan).where(ExpenseLoan.archived.is_(False), ExpenseLoan.received_date <= end)
                       .order_by(ExpenseLoan.received_date, ExpenseLoan.id))
    return [loan for loan in loans if loan.outstanding or any(r.date >= start for r in loan.repayments)]


def _repayments(db: Session, start: dt.date, end: dt.date) -> list:
    return list(db.scalars(select(ExpenseLoanRepayment).where(
        ExpenseLoanRepayment.date >= start, ExpenseLoanRepayment.date <= end,
    ).order_by(ExpenseLoanRepayment.date, ExpenseLoanRepayment.id)))


def _cards(db: Session, start: dt.date, end: dt.date) -> list:
    return list(db.scalars(select(ExpenseCard).where(ExpenseCard.archived.is_(False))
                           .order_by(ExpenseCard.lender, ExpenseCard.last4)))


def _department(item) -> str:
    return item.department.name if item.department else ""


DATASETS: dict[str, Dataset] = {d.key: d for d in (
    Dataset("subscriptions", "Subscriptions & memberships", "subscriptions",
            _fields("subscriptions") + (
                Column("per_month", "A month", lambda s: _plain(service.per_month(s))),
            ), _subscriptions, "running at any time in the dates"),
    Dataset("purchases", "Purchases", "purchases",
            _fields("purchases") + (Column("receipt", "Receipt", _file),),
            _purchases, "bought in the dates", files="purchases"),
    Dataset("contractor_payments", "Contractor payments", "contractors", (
        Column("date", "Date", lambda p: dates.fmt(p.date)),
        Column("contractor", "Contractor", lambda p: p.contractor.name),
        Column("country", "Country", lambda p: p.contractor.country or ""),
        Column("work", "Work", lambda p: p.contractor.work or ""),
        Column("department", "Department", lambda p: _department(p.contractor)),
        Column("amount", "Amount", lambda p: _plain(p.amount), amount=True),
        Column("currency", "Currency", lambda p: p.currency),
        Column("reference", "Reference", lambda p: p.reference or ""),
        Column("invoice", "Invoice", _file),
        Column("notes", "Notes", lambda p: p.notes or "", default=False),
    ), _payments, "paid in the dates", files="contractors"),
    Dataset("loans", "Loans", "loans",
            _fields("loans", private_notes=True) + (
                Column("repaid", "Repaid", lambda loan: _plain(loan.repaid)),
                Column("outstanding", "Outstanding", lambda loan: _plain(loan.outstanding)),
                Column("status", "Status", lambda loan: loan.status),
            ), _loans, "received by the end date and still owed, or repaid since the start"),
    Dataset("loan_repayments", "Loan repayments", "loans", (
        Column("date", "Date", lambda r: dates.fmt(r.date)),
        Column("lender", "Lender", lambda r: r.loan.lender),
        Column("amount", "Amount", lambda r: _plain(r.amount), amount=True),
        Column("currency", "Currency", lambda r: r.loan.currency),
        Column("notes", "Notes (internal)", lambda r: r.notes or "", default=False, private=True),
    ), _repayments, "repaid in the dates"),
    Dataset("cards", "Credit cards", "cards", _fields("cards"), _cards, "all current cards"),
)}


def allowed(can_see: Callable[[str], bool]) -> list[Dataset]:
    return [d for d in DATASETS.values() if can_see(d.kind)]


# Ticked to start with: the few columns an accountant needs; tick more on the Export tab.
MINIMAL = {
    "subscriptions": ["name", "department_id", "amount", "currency", "period"],
    "purchases": ["date", "description", "amount", "vat", "currency"],
    "contractor_payments": ["date", "contractor", "amount", "currency"],
    "loans": ["lender", "amount", "currency", "received_date", "outstanding"],
    "loan_repayments": ["date", "lender", "amount", "currency"],
    "cards": ["lender", "last4", "kind"],
}


def remembered(db: Session) -> dict[str, list[str]]:
    """The columns last chosen for each table, else its defaults."""
    saved = {row.dataset: row.columns for row in db.scalars(select(ExpenseExportColumns))}
    out = {}
    for d in DATASETS.values():
        try:
            keys = [k for k in json.loads(saved[d.key]) if d.column(k)] if d.key in saved else None
        except ValueError:
            keys = None
        out[d.key] = keys if keys is not None else list(MINIMAL[d.key])
    return out


def remember(db: Session, chosen: dict[str, list[str]]) -> None:
    for key, columns in chosen.items():
        row = db.get(ExpenseExportColumns, key)
        if row is None:
            db.add(ExpenseExportColumns(dataset=key, columns=json.dumps(columns)))
        else:
            row.columns = json.dumps(columns)


# ---------------------------------------------------------------- building the files


@dataclass
class Table:
    dataset: Dataset
    columns: list[Column]
    rows: list  # the items
    totals: dict  # currency -> amount (when the amount column is in it)

    def cells(self, item) -> list[str]:
        return [c.get(item) for c in self.columns]


@dataclass
class Export:
    start: dt.date
    end: dt.date
    tables: list[Table]
    files: list[tuple[str, bytes]]  # receipts and invoices: (name in the export, bytes)

    @property
    def period(self) -> str:
        return f"{dates.fmt(self.start)} to {dates.fmt(self.end)}"

    @property
    def slug(self) -> str:
        return f"{self.start:%Y-%m-%d} to {self.end:%Y-%m-%d}"


def build(db: Session, start: dt.date, end: dt.date, chosen: dict[str, list[str]], can_see: Callable[[str], bool],
          receipts: bool, for_email: bool) -> Export:
    """The tables (in the page's order) with their chosen columns, private ones left out for email."""
    if end < start:
        raise ExpenseError("The end date is before the start date.")
    if not chosen:
        raise ExpenseError("Please tick at least one table to export.")
    tables, files, used = [], [], set()
    for d in DATASETS.values():
        if d.key not in chosen:
            continue
        if not can_see(d.kind):
            raise ExpenseError(f"You may not see {d.title}.")
        columns = [c for c in d.columns if c.key in chosen[d.key] and not (for_email and c.private)]
        if not columns:
            raise ExpenseError(f"Please tick at least one column for {d.title}.")
        items = d.rows(db, start, end)
        totals: dict = defaultdict(Decimal)
        amount = next((c for c in columns if c.amount), None)
        if amount is not None:
            for item in items:
                totals[_currency(item)] += Decimal(getattr(item, "amount"))
        tables.append(Table(d, columns, items, dict(totals)))
        if receipts and d.files:
            for item in items:
                path = service.file_path(d.files, item.stored_name)
                if path is not None:
                    files.append((_unique(_file_name(d, item), used), path.read_bytes()))
    return Export(start, end, tables, files)


def _currency(item) -> str:
    return getattr(item, "currency", None) or item.loan.currency


def _file_name(d: Dataset, item) -> str:
    who = item.description if d.key == "purchases" else item.contractor.name
    stem = re.sub(r"[^\w .,&()-]+", "", f"{item.date:%Y-%m-%d} {who}")[:60].strip()
    return f"{'Receipts' if d.key == 'purchases' else 'Invoices'}/{stem} - {item.file_name}"


def _unique(name: str, used: set) -> str:
    candidate, n = name, 1
    while candidate in used:
        n += 1
        stem, dot, ext = name.rpartition(".")
        candidate = f"{stem} ({n}).{ext}" if dot else f"{name} ({n})"
    used.add(candidate)
    return candidate


def csv_files(export: Export) -> list[tuple[str, bytes]]:
    out = []
    for table in export.tables:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([c.label for c in table.columns])
        for item in table.rows:
            writer.writerow(table.cells(item))
        out.append((f"{table.dataset.title} {export.slug}.csv".replace("&", "and"),
                    buffer.getvalue().encode("utf-8-sig")))  # the BOM: Excel reads £ and accents right
    return out


def pdf(export: Export, company: str, number: str = "") -> bytes:
    from weasyprint import HTML

    from app.templating import templates

    html = templates.get_template("expenses/export_pdf.html").render(
        export=export, company=company, number=number, totals_text=totals_text, generated=dates.fmt(dt.date.today()))
    return HTML(string=html).write_pdf()


def documents(export: Export, kind: str, company: str, number: str = "") -> list[tuple[str, bytes]]:
    if kind == "pdf":
        return [(f"{company} expenses {export.slug}.pdf", pdf(export, company, number))]
    return csv_files(export)


def zipped(parts: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts:
            archive.writestr(name, data)
    return buffer.getvalue()


def summary(export: Export, kind: str) -> str:
    tables = ", ".join(f"{t.dataset.title} ({len(t.rows)})" for t in export.tables)
    files = f", {len(export.files)} receipt(s) and invoice(s)" if export.files else ""
    return f"{export.period}, {kind.upper()}: {tables}{files}"


def senders() -> list[tuple[str, str]]:
    """Who accountant emails can come from: the accountants' own mailbox first (the default), then the
    app's usual one. Both are set in the server's settings file only."""
    s = get_settings()
    out = []
    if s.expenses_smtp_configured:
        out.append(("expenses", s.expenses_smtp_from))
    if s.smtp_configured:
        out.append(("main", s.smtp_from))
    return out


def email(db: Session, export: Export, kind: str, accountant, note: str, user, company: str, number: str = "",
          sender: str = "") -> str:
    """Send the export to the accountant (dev and staging redirect as usual). Returns the address."""
    from app.services import email as mail

    choices = dict(senders())
    if not choices:
        raise ExpenseError("Email isn't set up on this server.")
    sender = sender if sender in choices else next(iter(choices))
    if not accountant.email:
        raise ExpenseError(f"{accountant.name} has no email address (HR Management → Accountants).")
    parts = documents(export, kind, company, number) + [(name.rpartition("/")[2], data) for name, data in export.files]
    if sum(len(data) for _, data in parts) > MAX_EMAIL_BYTES:
        raise ExpenseError("That's over 20 MB to email: leave out the receipts, or send fewer dates at a time.")
    message = mail.build_message(accountant.email, f"{company}: expenses {export.period}", "expenses_export", {
        "name": accountant.name, "company": company, "period": export.period, "note": note.strip()[:2000],
        "tables": [(t.dataset.title, len(t.rows), totals_text(t.totals)) for t in export.tables],
        "files": len(export.files)})
    for name, data in parts:
        main, sub = _mime(name)
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    mail.send(message, sender)
    service.log(db, user, "emailed", "export", None,
                f"To {accountant.label} <{accountant.email}> from {choices[sender]}: {summary(export, kind)}")
    return accountant.email


def _mime(name: str) -> tuple[str, str]:
    ext = name.rpartition(".")[2].lower()
    return {"pdf": ("application", "pdf"), "csv": ("text", "csv"), "jpg": ("image", "jpeg"),
            "png": ("image", "png")}.get(ext, ("application", "octet-stream"))


def history(db: Session, limit: int = 15) -> list:
    from app.expenses.models import ExpenseLog

    return list(db.scalars(select(ExpenseLog).where(ExpenseLog.kind == "export")
                           .order_by(ExpenseLog.at.desc(), ExpenseLog.id.desc()).limit(limit)))


def counts(db: Session, start: dt.date, end: dt.date, can_see: Callable[[str], bool]) -> dict[str, int]:
    """How many rows each table the user may see would have for these dates (shown by each table)."""
    return {d.key: len(d.rows(db, start, end)) for d in allowed(can_see)}


QUARTER_MONTHS = {1: "Jan–Mar", 2: "Apr–Jun", 3: "Jul–Sep", 4: "Oct–Dec"}


def quarters(today: dt.date, count: int = 12) -> list[tuple[str, dt.date, dt.date]]:
    """The Export tab's periods: this quarter (to today) and the 11 before it, the last 3 years, newest
    first; a new quarter appears, and the oldest goes, on its first day."""
    first = dt.date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    out = []
    for i in range(count):
        start = service.add_months(first, -3 * i)
        end = service.add_months(start, 3) - dt.timedelta(days=1)
        number = (start.month - 1) // 3 + 1
        label = f"Q{number} {start.year} ({QUARTER_MONTHS[number]})"
        if i == 0:
            end, label = today, f"{label}, to today"
        out.append((label, start, end))
    return out


def last_quarter(today: dt.date) -> tuple[dt.date, dt.date]:
    """The last whole quarter: what the Export tab starts with."""
    _, start, end = quarters(today, 2)[1]
    return start, end

