"""Expenses: one field list per tab (it draws the form, the table and, later, the export columns),
checking what was typed, the log, receipts and invoices on disk, and the Overview's totals.

Never stored: card numbers beyond the last 4 digits, CVVs, bank details (a long run of digits or
an IBAN anywhere is refused)."""
import calendar
import datetime as dt
import os
import re
import secrets
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.expenses.models import (CARD_KINDS, CURRENCIES, LENDER_KINDS, PER_MONTH, PERIODS, RATE_UNITS, SOURCES,
                                 SYMBOLS, ExpenseCard, ExpenseContractor, ExpenseContractorPayment,
                                 ExpenseDepartment, ExpenseLoan, ExpenseLoanRepayment, ExpenseLog, ExpensePurchase,
                                 ExpenseSubscription)
from app.services import dates

MAX_FILE_BYTES = 10 * 1024 * 1024
FILE_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}
PROMOTION_WARNING_DAYS = 60
RENEWAL_DAYS = 30
# A card number as people type it: 13-19 digits in one run, in fours, or 4-6-5 (Amex); and it
# passes the Luhn check (so order numbers like 203-1234567-1234567 are fine).
CARD_NUMBER = re.compile(r"(?<![\d-])(?:\d{13,19}|\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}[ -]\d{6}[ -]\d{5})(?![\d-])")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}\b")


class ExpenseError(ValueError):
    """Something typed that can't be saved; the message says what to change."""


# ---------------------------------------------------------------- money


def money(amount, currency: str | None = "GBP") -> str:
    if amount is None or amount == "":
        return ""
    value = Decimal(amount)
    sign = "−" if value < 0 else ""
    return f"{sign}{SYMBOLS.get(currency or 'GBP', (currency or '') + ' ')}{abs(value):,.2f}"


def totals_text(totals: dict[str, Decimal]) -> str:
    """{"GBP": 12, "USD": 3} as "£12.00 · $3.00" (GBP first); "" when there's nothing."""
    order = sorted(totals, key=lambda c: (CURRENCIES.index(c) if c in CURRENCIES else 99, c))
    return " · ".join(money(totals[c], c) for c in order if totals[c])


# ---------------------------------------------------------------- the fields of each tab


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "text"  # text, textarea, money, number, date, choice, currency, department, card, last4, email
    required: bool = False
    choices: dict | None = None
    listed: bool = False  # a column in the tab's table
    hint: str = ""
    maxlength: int = 200
    wide: bool = False


@dataclass(frozen=True)
class Kind:
    key: str
    title: str
    one: str  # "subscription"
    model: type
    fields: tuple[Field, ...]
    name: Callable  # an item's name, for the log and headings
    columns: tuple = ()  # extra computed columns: (label, function(item, today) -> str)
    order: tuple = ()
    search: tuple[str, ...] = ()
    has_department: bool = True

    @property
    def permission(self) -> str:
        return f"expenses.{self.key}"


def _currency(name: str = "currency") -> Field:
    return Field(name, "Currency", "currency", required=True)


NOTES = Field("notes", "Notes", "textarea", maxlength=4000, wide=True)
INTERNAL_NOTES = Field("notes", "Internal notes", "textarea", maxlength=4000, wide=True,
                       hint="For you only: never sent to the accountant.")


def add_months(day: dt.date, months: int) -> dt.date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return dt.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


STEP_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def next_renewal(sub: ExpenseSubscription, today: dt.date) -> dt.date | None:
    """The renewal date on or after today (rolled on by its period), None once cancelled."""
    if sub.renewal_date is None or (sub.cancelled_date and sub.cancelled_date <= today):
        return None
    day, steps = sub.renewal_date, 0
    while day < today and steps < 600:
        steps += 1
        day = add_months(sub.renewal_date, STEP_MONTHS.get(sub.period, 1) * steps)
    return day


def running(sub: ExpenseSubscription, today: dt.date) -> bool:
    return not sub.archived and not (sub.cancelled_date and sub.cancelled_date <= today)


def per_month(sub: ExpenseSubscription) -> Decimal:
    return (Decimal(sub.amount) * PER_MONTH.get(sub.period, Decimal(1))).quantize(Decimal("0.01"))


def promotion_state(card: ExpenseCard, today: dt.date) -> str:
    """"ending" (within 60 days), "ended", "on" or ""."""
    if card.promotion_end is None:
        return ""
    if card.promotion_end < today:
        return "ended"
    return "ending" if (card.promotion_end - today).days <= PROMOTION_WARNING_DAYS else "on"


def _paid(contractor: ExpenseContractor, _today) -> str:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for p in contractor.payments:
        totals[p.currency] += Decimal(p.amount)
    return totals_text(totals)


def _last_paid(contractor: ExpenseContractor, _today) -> str:
    return dates.fmt(contractor.payments[0].date) if contractor.payments else ""


def _renewal(sub: ExpenseSubscription, today) -> str:
    day = next_renewal(sub, today)
    return dates.fmt(day) if day else ("Cancelled" if sub.cancelled_date and sub.cancelled_date <= today else "")


def _promo(card: ExpenseCard, today) -> str:
    state = promotion_state(card, today)
    if not state:
        return ""
    end = dates.fmt(card.promotion_end)
    if state == "ending":
        return f"Ends {end} (in {(card.promotion_end - today).days} days)"
    return f"Ended {end}" if state == "ended" else f"Until {end}"


KINDS: dict[str, Kind] = {k.key: k for k in (
    Kind("subscriptions", "Subscriptions & memberships", "subscription", ExpenseSubscription, (
        Field("name", "Name", required=True, listed=True, hint="e.g. Hostinger, Claude, GS1 barcodes, a phone SIM"),
        Field("provider", "Provider", listed=True),
        Field("purpose", "What it's for", maxlength=300, wide=True),
        Field("department_id", "Department", "department", listed=True),
        Field("amount", "Amount", "money", required=True, listed=True),
        _currency(),
        Field("period", "Paid", "choice", required=True, choices=PERIODS, listed=True),
        Field("start_date", "Started", "date", listed=True),
        Field("renewal_date", "Renews on", "date", hint="Any renewal date; the next one is worked out."),
        Field("cancelled_date", "Cancelled on", "date"),
        Field("card_id", "Paid with", "card", listed=True),
        NOTES),
        name=lambda s: s.name,
        columns=(("A month", lambda s, t: money(per_month(s), s.currency)), ("Next renewal", _renewal)),
        order=(ExpenseSubscription.name,), search=("name", "provider", "purpose", "notes")),
    Kind("purchases", "Purchases", "purchase", ExpensePurchase, (
        Field("date", "Date", "date", required=True, listed=True),
        Field("source", "Bought on", "choice", required=True, choices=SOURCES, listed=True),
        Field("seller", "Seller", listed=True),
        Field("description", "What was bought", required=True, listed=True, maxlength=300, wide=True),
        Field("department_id", "Department", "department", listed=True),
        Field("amount", "Amount paid", "money", required=True, listed=True, hint="Including VAT"),
        Field("vat", "Of which VAT", "money"),
        _currency(),
        Field("card_id", "Paid with", "card", listed=True),
        Field("reference", "Order number", maxlength=100),
        NOTES),
        name=lambda p: p.description,
        columns=(("Receipt", lambda p, t: "✓" if p.stored_name else ""),),
        order=(ExpensePurchase.date.desc(), ExpensePurchase.id.desc()),
        search=("description", "seller", "reference", "notes")),
    Kind("contractors", "Contractors", "contractor", ExpenseContractor, (
        Field("name", "Name", required=True, listed=True),
        Field("country", "Country", listed=True, maxlength=100, hint="e.g. Pakistan, India, England"),
        Field("work", "Work they do", listed=True, maxlength=300, wide=True),
        Field("department_id", "Department", "department", listed=True),
        Field("rate", "Rate", "money"),
        Field("rate_unit", "Rate is", "choice", choices=RATE_UNITS),
        _currency(),
        Field("email", "Email", "email"),
        Field("start_date", "Started", "date"),
        Field("end_date", "Finished", "date"),
        NOTES),
        name=lambda c: c.name,
        columns=(("Paid so far", _paid), ("Last paid", _last_paid)),
        order=(ExpenseContractor.name,), search=("name", "country", "work", "notes")),
    Kind("loans", "Loans", "loan", ExpenseLoan, (
        Field("lender", "Lender", required=True, listed=True, hint="The person or company that lent the money"),
        Field("lender_kind", "Lender is", "choice", required=True, choices=LENDER_KINDS, listed=True),
        Field("amount", "Amount borrowed", "money", required=True, listed=True),
        _currency(),
        Field("received_date", "Received on", "date", required=True, listed=True),
        Field("due_date", "Repay by", "date", listed=True),
        Field("terms", "Terms", maxlength=300, wide=True, hint="e.g. interest-free, £500 a month"),
        INTERNAL_NOTES),
        name=lambda loan: f"{loan.lender} ({money(loan.amount, loan.currency)})",
        columns=(("Repaid", lambda loan, t: money(loan.repaid, loan.currency)),
                 ("Outstanding", lambda loan, t: money(loan.outstanding, loan.currency)),
                 ("Status", lambda loan, t: loan.status)),
        order=(ExpenseLoan.received_date.desc(), ExpenseLoan.id.desc()),
        search=("lender", "terms", "notes"), has_department=False),
    Kind("cards", "Credit cards", "card", ExpenseCard, (
        Field("lender", "Card issuer", required=True, listed=True, maxlength=100, hint="e.g. Barclaycard, Amex"),
        Field("last4", "Last 4 digits", "last4", required=True, listed=True,
              hint="Only the last 4 digits: never the full number, the CVV or bank details."),
        Field("kind", "Card is", "choice", required=True, choices=CARD_KINDS, listed=True),
        Field("holder", "Card holder", listed=True, maxlength=100, hint="e.g. the director"),
        Field("credit_limit", "Credit limit", "money", listed=True),
        _currency(),
        Field("promotion", "Promotion", hint="e.g. 0% on purchases"),
        Field("promotion_rate", "Promotion rate (%)", "number"),
        Field("promotion_start", "Promotion starts", "date"),
        Field("promotion_end", "Promotion ends", "date"),
        NOTES),
        name=lambda c: c.label,
        columns=(("Promotion", lambda c, t: " ".join(x for x in (c.promotion or "", _promo(c, t)) if x)),),
        order=(ExpenseCard.lender, ExpenseCard.last4), search=("lender", "last4", "holder", "promotion", "notes"),
        has_department=False),
)}
TAB_ORDER = ("overview", *KINDS, "departments")


# ---------------------------------------------------------------- reading and checking a form


def _luhn(digits: str) -> bool:
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def looks_like_card_or_bank(text: str) -> bool:
    """A full card number or an IBAN somewhere in `text`."""
    for m in CARD_NUMBER.finditer(text):
        if _luhn(re.sub(r"\D", "", m.group(0))):
            return True
    return bool(IBAN.search(text.upper()))


def _clean_text(value: str, label: str, maxlength: int) -> str | None:
    text = value.strip()
    if not text:
        return None
    if looks_like_card_or_bank(text):
        raise ExpenseError(f"{label}: no card numbers or bank details here (only a card's last 4 digits).")
    if len(text) > maxlength:
        raise ExpenseError(f"{label} is too long (at most {maxlength} characters).")
    return text


def _decimal(value: str, label: str, places: int = 2) -> Decimal | None:
    text = value.strip().replace(",", "").lstrip("£€$¥₹")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ExpenseError(f"{label} must be a number, like 12.50.") from exc
    if not number.is_finite() or number < 0 or number >= Decimal(10) ** 10:
        raise ExpenseError(f"{label} must be 0 or more.")
    return number.quantize(Decimal(1).scaleb(-places))


def parse(db: Session, kind: Kind, form: dict, item=None) -> dict:
    """The form's values for `kind`'s fields, checked; ExpenseError says what to fix."""
    values: dict = {}
    for f in kind.fields:
        raw = str(form.get(f.name) or "")
        if f.type in ("text", "textarea", "email"):
            value = _clean_text(raw, f.label, f.maxlength)
            if value and f.type == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
                raise ExpenseError(f"{f.label} doesn't look like an email address.")
        elif f.type == "money":
            value = _decimal(raw, f.label)
        elif f.type == "number":
            value = _decimal(raw, f.label)
            if value is not None and value > 100:
                raise ExpenseError(f"{f.label} must be 100 or less.")
        elif f.type == "date":
            try:
                value = dates.parse(raw, f.label.lower())
            except dates.DateError as exc:
                raise ExpenseError(str(exc)) from exc
        elif f.type in ("choice", "currency"):
            choices = CURRENCIES if f.type == "currency" else f.choices
            value = raw.strip() or None
            if value is not None and value not in choices:
                raise ExpenseError(f"Please choose the {f.label.lower()} from the list.")
        elif f.type == "last4":
            value = raw.strip()
            if not re.fullmatch(r"\d{4}", value):
                raise ExpenseError("Last 4 digits: exactly 4 digits, nothing more.")
        elif f.type in ("department", "card"):
            value = int(raw) if raw.strip().isdigit() else None
            model = ExpenseDepartment if f.type == "department" else ExpenseCard
            if value is not None and db.get(model, value) is None:
                raise ExpenseError(f"Please choose the {f.label.lower()} from the list.")
        else:  # pragma: no cover
            raise AssertionError(f.type)
        if f.required and value in (None, ""):
            raise ExpenseError(f"Please fill in {f.label.lower()}.")
        values[f.name] = value
    for start, end, label in (("start_date", "end_date", "finished"), ("promotion_start", "promotion_end", "promotion ends")):
        if values.get(start) and values.get(end) and values[end] < values[start]:
            raise ExpenseError(f"The {label} date is before the start.")
    if kind.key == "purchases" and values.get("vat") and values["vat"] > values["amount"]:
        raise ExpenseError("The VAT can't be more than the amount paid.")
    return values


def form_values(kind: Kind, item) -> dict:
    """An item's values as the form shows them."""
    out = {}
    for f in kind.fields:
        value = getattr(item, f.name)
        if value is None:
            out[f.name] = ""
        elif f.type == "date":
            out[f.name] = dates.fmt(value)
        elif f.type in ("money", "number"):
            out[f.name] = f"{Decimal(value):.2f}"
        else:
            out[f.name] = str(value)
    return out


def defaults(kind: Kind, today: dt.date) -> dict:
    values = {"currency": "GBP", "period": "monthly", "source": "amazon", "lender_kind": "person", "kind": "business"}
    if kind.key == "purchases":
        values["date"] = dates.fmt(today)
    return values


def show(kind: Kind, f: Field, item) -> str:
    """One field of an item as the table and the details show it."""
    value = getattr(item, f.name)
    if value is None or value == "":
        return ""
    if f.type == "money":
        return money(value, getattr(item, "currency", "GBP"))
    if f.type == "number":
        return f"{Decimal(value):g}"
    if f.type == "date":
        return dates.fmt(value)
    if f.type == "choice":
        return f.choices.get(value, value)
    if f.type == "department":
        return item.department.name if item.department else ""
    if f.type == "card":
        return item.card.label if item.card else ""
    return str(value)


# ---------------------------------------------------------------- saving, archiving, the log


def log(db: Session, user, action: str, kind: str, item_id: int | None, detail: str | None = None) -> None:
    db.add(ExpenseLog(user_id=getattr(user, "id", None), who=(getattr(user, "email", None) or "Claude")[:320],
                      action=action, kind=kind, item_id=item_id, detail=(detail or None)))


def _changes(kind: Kind, item, values: dict) -> list[str]:
    changed = []
    for f in kind.fields:
        old = getattr(item, f.name)
        new = values[f.name]
        if (Decimal(old) if f.type in ("money", "number") and old is not None else old) != new:
            changed.append(f.label)
    return changed


def create(db: Session, kind: Kind, form: dict, user):
    values = parse(db, kind, form)
    item = kind.model(**values)
    db.add(item)
    db.flush()
    log(db, user, "added", kind.key, item.id, kind.name(item))
    return item


def update(db: Session, kind: Kind, item, form: dict, user) -> list[str]:
    values = parse(db, kind, form, item)
    changed = _changes(kind, item, values)
    for name, value in values.items():
        setattr(item, name, value)
    if changed:
        log(db, user, "changed", kind.key, item.id, f"{kind.name(item)}: " + ", ".join(changed))
    return changed


def set_archived(db: Session, kind: Kind, item, archived: bool, user) -> None:
    if item.archived != archived:
        item.archived = archived
        log(db, user, "archived" if archived else "restored", kind.key, item.id, kind.name(item))


def rows(db: Session, kind: Kind, show_archived: bool = False, q: str = "", department: int | None = None,
         date_from: dt.date | None = None, date_to: dt.date | None = None) -> list:
    query = select(kind.model).where(kind.model.archived.is_(show_archived)).order_by(*kind.order)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(*(getattr(kind.model, name).ilike(like) for name in kind.search)))
    if department and kind.has_department:
        query = query.where(kind.model.department_id == department)
    if kind.key == "purchases":
        if date_from:
            query = query.where(ExpensePurchase.date >= date_from)
        if date_to:
            query = query.where(ExpensePurchase.date <= date_to)
    return list(db.scalars(query))


def history(db: Session, kind: str, item_id: int, limit: int = 30) -> list[ExpenseLog]:
    return list(db.scalars(select(ExpenseLog).where(ExpenseLog.kind == kind, ExpenseLog.item_id == item_id)
                           .order_by(ExpenseLog.at.desc(), ExpenseLog.id.desc()).limit(limit)))


def departments(db: Session, include: int | None = None) -> list[ExpenseDepartment]:
    """The active departments (and `include`, the one an item already has, even if switched off)."""
    return list(db.scalars(select(ExpenseDepartment)
                           .where(or_(ExpenseDepartment.active.is_(True), ExpenseDepartment.id == (include or 0)))
                           .order_by(ExpenseDepartment.position, ExpenseDepartment.name)))


def cards(db: Session, include: int | None = None) -> list[ExpenseCard]:
    return list(db.scalars(select(ExpenseCard)
                           .where(or_(ExpenseCard.archived.is_(False), ExpenseCard.id == (include or 0)))
                           .order_by(ExpenseCard.lender, ExpenseCard.last4)))


# ---------------------------------------------------------------- payments and repayments


def add_payment(db: Session, contractor: ExpenseContractor, form: dict, user,
                file: tuple[str, bytes] | None = None) -> ExpenseContractorPayment:
    try:
        day = dates.parse(str(form.get("date") or ""), "payment date", required=True)
    except dates.DateError as exc:
        raise ExpenseError(str(exc)) from exc
    amount = _decimal(str(form.get("amount") or ""), "Amount")
    if not amount:
        raise ExpenseError("Please enter the amount paid.")
    currency = str(form.get("currency") or contractor.currency)
    if currency not in CURRENCIES:
        raise ExpenseError("Please choose the currency from the list.")
    payment = ExpenseContractorPayment(
        contractor=contractor, date=day, amount=amount, currency=currency,
        reference=_clean_text(str(form.get("reference") or ""), "Reference", 100),
        notes=_clean_text(str(form.get("notes") or ""), "Notes", 2000))
    if file and file[1]:
        payment.file_name, payment.stored_name = store_file("contractors", *file)
    db.add(payment)
    db.flush()
    log(db, user, "payment added", "contractors", contractor.id,
        f"{contractor.name}: {money(amount, currency)} on {dates.fmt(day)}" + (" with invoice" if payment.stored_name else ""))
    return payment


def remove_payment(db: Session, payment: ExpenseContractorPayment, user) -> None:
    log(db, user, "payment removed", "contractors", payment.contractor_id,
        f"{payment.contractor.name}: {money(payment.amount, payment.currency)} on {dates.fmt(payment.date)}"
        + (f" (invoice {payment.file_name})" if payment.file_name else ""))
    _remove_file("contractors", payment.stored_name)
    db.delete(payment)


def add_repayment(db: Session, loan: ExpenseLoan, form: dict, user) -> ExpenseLoanRepayment:
    try:
        day = dates.parse(str(form.get("date") or ""), "repayment date", required=True)
    except dates.DateError as exc:
        raise ExpenseError(str(exc)) from exc
    amount = _decimal(str(form.get("amount") or ""), "Amount")
    if not amount:
        raise ExpenseError("Please enter the amount repaid.")
    if amount > loan.outstanding:
        raise ExpenseError(f"That's more than is outstanding ({money(loan.outstanding, loan.currency)}).")
    repayment = ExpenseLoanRepayment(loan=loan, date=day, amount=amount,
                                     notes=_clean_text(str(form.get("notes") or ""), "Notes", 2000))
    db.add(repayment)
    db.flush()
    log(db, user, "repayment added", "loans", loan.id, f"{loan.lender}: {money(amount, loan.currency)} on {dates.fmt(day)}")
    return repayment


def remove_repayment(db: Session, repayment: ExpenseLoanRepayment, user) -> None:
    loan = repayment.loan
    log(db, user, "repayment removed", "loans", loan.id,
        f"{loan.lender}: {money(repayment.amount, loan.currency)} on {dates.fmt(repayment.date)}")
    db.delete(repayment)


# ---------------------------------------------------------------- receipts and invoices


def _folder(kind: str) -> Path:
    return Path(get_settings().upload_dir) / "expenses" / kind


def file_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def store_file(kind: str, filename: str, data: bytes) -> tuple[str, str]:
    """Check and keep an uploaded receipt or invoice: (its name, the name it's stored under)."""
    name = os.path.basename(filename or "").strip() or "file"
    if len(data) > MAX_FILE_BYTES:
        raise ExpenseError(f"{name} is over 10 MB.")
    file_kind = file_type(data)
    if file_kind is None:
        raise ExpenseError(f"{name} isn't a PDF, JPG or PNG.")
    stored = f"{secrets.token_hex(16)}.{file_kind}"
    folder = _folder(kind)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stored).write_bytes(data)
    return name[:255], stored


def file_path(kind: str, stored: str | None) -> Path | None:
    if not stored or not re.fullmatch(r"[0-9a-f]{32}\.(pdf|jpg|png)", stored):
        return None
    path = _folder(kind) / stored
    return path if path.is_file() else None


def _remove_file(kind: str, stored: str | None) -> None:
    if (path := file_path(kind, stored)) is not None:
        path.unlink(missing_ok=True)


def set_receipt(db: Session, purchase: ExpensePurchase, filename: str, data: bytes, user) -> None:
    replaced = purchase.file_name
    purchase.file_name, stored = store_file("purchases", filename, data)
    _remove_file("purchases", purchase.stored_name)
    purchase.stored_name = stored
    log(db, user, "receipt replaced" if replaced else "receipt added", "purchases", purchase.id,
        f"{purchase.description}: {purchase.file_name}" + (f" (was {replaced})" if replaced else ""))


# ---------------------------------------------------------------- departments


def add_department(db: Session, name: str, user) -> ExpenseDepartment:
    name = (_clean_text(name, "Name", 100) or "")
    if not name:
        raise ExpenseError("Please type the department's name.")
    if db.scalar(select(ExpenseDepartment).where(ExpenseDepartment.name.ilike(name))):
        raise ExpenseError(f"There's already a department called {name}.")
    last = db.scalar(select(ExpenseDepartment.position).order_by(ExpenseDepartment.position.desc()).limit(1)) or 0
    department = ExpenseDepartment(name=name, active=True, position=last + 1)
    db.add(department)
    db.flush()
    log(db, user, "added", "departments", department.id, name)
    return department


def rename_department(db: Session, department: ExpenseDepartment, name: str, user) -> None:
    name = (_clean_text(name, "Name", 100) or "")
    if not name:
        raise ExpenseError("Please type the department's name.")
    clash = db.scalar(select(ExpenseDepartment).where(ExpenseDepartment.name.ilike(name),
                                                      ExpenseDepartment.id != department.id))
    if clash:
        raise ExpenseError(f"There's already a department called {name}.")
    if name != department.name:
        log(db, user, "renamed", "departments", department.id, f"{department.name} → {name}")
        department.name = name


def set_department_active(db: Session, department: ExpenseDepartment, active: bool, user) -> None:
    if department.active != active:
        department.active = active
        log(db, user, "switched on" if active else "switched off", "departments", department.id, department.name)


# ---------------------------------------------------------------- the Overview


@dataclass
class Overview:
    monthly: dict = field(default_factory=dict)  # department name -> {currency: a month}
    monthly_total: dict = field(default_factory=dict)
    renewals: list = field(default_factory=list)  # (date, subscription)
    months: list = field(default_factory=list)  # (first day, purchases {cur: x}, contractors {cur: x})
    loans_outstanding: dict = field(default_factory=dict)
    open_loans: list = field(default_factory=list)
    promotions: list = field(default_factory=list)  # (card, state)


def overview(db: Session, can_see: Callable[[str], bool], today: dt.date, months: int = 6) -> Overview:
    out = Overview()
    if can_see("subscriptions"):
        monthly: dict = defaultdict(lambda: defaultdict(Decimal))
        total: dict = defaultdict(Decimal)
        for sub in db.scalars(select(ExpenseSubscription).where(ExpenseSubscription.archived.is_(False))):
            if not running(sub, today):
                continue
            cost = per_month(sub)
            monthly[sub.department.name if sub.department else "No department"][sub.currency] += cost
            total[sub.currency] += cost
            day = next_renewal(sub, today)
            if day and (day - today).days <= RENEWAL_DAYS:
                out.renewals.append((day, sub))
        out.monthly = {name: dict(v) for name, v in sorted(monthly.items())}
        out.monthly_total = dict(total)
        out.renewals.sort(key=lambda pair: (pair[0], pair[1].name))
    first = add_months(today.replace(day=1), -(months - 1))
    buckets = {add_months(first, i): (defaultdict(Decimal), defaultdict(Decimal)) for i in range(months)}
    if can_see("purchases"):
        for p in db.scalars(select(ExpensePurchase).where(ExpensePurchase.archived.is_(False),
                                                          ExpensePurchase.date >= first)):
            buckets[p.date.replace(day=1)][0][p.currency] += Decimal(p.amount)
    if can_see("contractors"):
        for p in db.scalars(select(ExpenseContractorPayment).where(ExpenseContractorPayment.date >= first)):
            buckets[p.date.replace(day=1)][1][p.currency] += Decimal(p.amount)
    out.months = [(month, dict(a), dict(b)) for month, (a, b) in sorted(buckets.items(), reverse=True)
                  if month <= today]
    if can_see("loans"):
        outstanding: dict = defaultdict(Decimal)
        for loan in db.scalars(select(ExpenseLoan).where(ExpenseLoan.archived.is_(False))
                               .order_by(ExpenseLoan.received_date)):
            if loan.outstanding:
                outstanding[loan.currency] += loan.outstanding
                out.open_loans.append(loan)
        out.loans_outstanding = dict(outstanding)
    if can_see("cards"):
        for card in db.scalars(select(ExpenseCard).where(ExpenseCard.archived.is_(False))
                               .order_by(ExpenseCard.promotion_end)):
            state = promotion_state(card, today)
            if state in ("ending", "ended") and (state == "ending" or (today - card.promotion_end).days <= 30):
                out.promotions.append((card, state))
    return out
