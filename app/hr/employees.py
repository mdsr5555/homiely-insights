"""Employees: the form's fields and checks, saving with a change log, masks, reminders, archiving
and the retention rule for hard deletes."""
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.hr import audit, countries, crypto, files
from app.hr.countries import COUNTRY_CHOICES, CURRENCY_CHOICES, ENGAGEMENT_TYPES, PAYMENT_METHODS, UK
from app.hr.models import (CONTRACT_TYPES, PAY_FREQUENCIES, PAY_TYPES, PENSION_OPTIONS, PENSION_RELIEF, RTW_CHECKS, STATUSES, STUDENT_LOANS,
                           Employee, Letter, PayRun, Payslip)
from app.models import User
from app.services import dates

# name -> (label, kind, extra). Sensitive fields (encrypted, masked, never logged) are marked.
SENSITIVE = {"date_of_birth": "Date of birth", "national_id": "National ID", "tax_id": "Tax ID", "ni_number": "NI number",
             "bank_account_name": "Account holder", "sort_code": "Sort code", "account_number": "Account number",
             "iban": "Account number or IBAN", "swift_bic": "SWIFT/BIC", "rtw_document_ref": "Right-to-work document reference"}
FIELDS = {
    # Personal
    "first_name": ("First name", "text", 100), "last_name": ("Last name", "text", 100),
    "preferred_name": ("Preferred name", "text", 100), "email": ("Email", "email", 320), "phone": ("Phone", "text", 50),
    "address": ("Home address (full local address)", "textarea", 1000), "date_of_birth": ("Date of birth", "date", None),
    "national_id": ("National ID (e.g. CNIC)", "text", 50), "tax_id": ("Tax ID (e.g. NTN)", "text", 50),
    "emergency_name": ("Emergency contact name", "text", 200), "emergency_relation": ("Relation", "text", 100),
    "emergency_phone": ("Emergency contact phone", "text", 50),
    # Employment
    "country": ("Country of employment", "choice", COUNTRY_CHOICES),
    "engagement_type": ("Engagement type", "choice", ENGAGEMENT_TYPES),
    "job_title": ("Job title", "text", 200), "department": ("Department", "text", 100),
    "line_manager_id": ("Line manager", "employee", None), "start_date": ("Start date", "date", None),
    "probation_end": ("Probation end date", "date", None), "end_date": ("End date", "date", None),
    "leaving_reason": ("Leaving reason", "textarea", 1000), "contract_type": ("Contract type", "choice", CONTRACT_TYPES),
    "hours_per_week": ("Hours per week", "decimal", (0, 100)), "work_location": ("Work location", "text", 200),
    "user_id": ("App user account", "user", None),
    # Pay
    "currency": ("Pay currency", "choice", CURRENCY_CHOICES),
    "pay_type": ("Pay type", "choice", PAY_TYPES), "annual_salary": ("Annual salary", "decimal", (0, 1_000_000_000)),
    "hourly_rate": ("Hourly rate", "decimal", (0, 1_000_000)), "pay_frequency": ("Pay frequency", "choice", PAY_FREQUENCIES),
    "payment_method": ("Payment method", "choice", PAYMENT_METHODS), "bank_name": ("Bank name", "text", 200),
    "bank_account_name": ("Account holder", "text", 200), "sort_code": ("Sort code", "sort_code", None),
    "account_number": ("Account number", "account", None), "iban": ("Account number or IBAN", "iban", None),
    "swift_bic": ("SWIFT/BIC", "swift", None),
    # UK tax
    "tax_code": ("Tax code", "tax_code", None), "ni_number": ("NI number", "ni", None),
    "ni_category": ("NI category letter", "ni_category", None), "student_loan": ("Student loan plan", "choice", STUDENT_LOANS),
    # Pension (none today: the details show only when a pension is switched on)
    "pension": ("Pension", "choice", PENSION_OPTIONS),
    "pension_scheme": ("Pension scheme", "text", 200), "pension_employee_pct": ("Employee pension %", "decimal", (0, 100)),
    "pension_employer_pct": ("Employer pension %", "decimal", (0, 100)),
    "pension_relief": ("Pension tax relief", "choice", PENSION_RELIEF),
    # Right to work
    "rtw_check_type": ("Check type", "choice", RTW_CHECKS), "rtw_check_date": ("Check date", "date", None),
    "rtw_document_ref": ("Document reference", "text", 100), "rtw_expiry": ("Permission expiry date", "date", None),
    "rtw_follow_up_due": ("Follow-up check due", "date", None),
}
SECTIONS = {
    "Personal": ["first_name", "last_name", "preferred_name", "email", "phone", "address", "date_of_birth",
                 "national_id", "tax_id", "emergency_name", "emergency_relation", "emergency_phone"],
    "Employment": ["country", "engagement_type", "job_title", "department", "line_manager_id", "start_date",
                   "probation_end", "contract_type", "hours_per_week", "work_location", "end_date", "leaving_reason", "user_id"],
    "Pay": ["currency", "pay_type", "annual_salary", "hourly_rate", "pay_frequency", "payment_method", "bank_name",
            "bank_account_name", "sort_code", "account_number", "iban", "swift_bic"],
    "UK tax": ["tax_code", "ni_number", "ni_category", "student_loan"],
    "Pension": ["pension", "pension_scheme", "pension_employee_pct", "pension_employer_pct", "pension_relief"],
    "Right to work": ["rtw_check_type", "rtw_check_date", "rtw_document_ref", "rtw_expiry", "rtw_follow_up_due"],
}
# Only for people employed in the UK (shown, saved and checked only then), and only for everyone else.
UK_ONLY = set(SECTIONS["UK tax"]) | set(SECTIONS["Right to work"]) | {"sort_code", "account_number", "pension_relief"}
OUTSIDE_UK_ONLY = {"iban", "swift_bic"}
PENSION_ONLY = {"pension_scheme", "pension_employee_pct", "pension_employer_pct", "pension_relief"}


def applies(name: str, country: str | None, pension: str | None = "scheme") -> bool:
    uk = (country or UK) == UK
    if name in PENSION_ONLY and pension != "scheme":
        return False
    return not ((name in UK_ONLY and not uk) or (name in OUTSIDE_UK_ONLY and uk))


def sections_for(country: str | None, pension: str | None = "none") -> dict[str, list[str]]:
    """The employee page's sections for someone employed in `country`, with the pension details
    only when they have a pension (empty sections left out)."""
    found = {section: [n for n in names if applies(n, country, pension)] for section, names in SECTIONS.items()}
    return {section: names for section, names in found.items() if names}


REQUIRED = ("first_name", "last_name")
NI_PATTERN = re.compile(r"^[A-Z]{2}\d{6}[A-D]$")  # the shape only (HMRC's own examples start QQ)


class EmployeeError(ValueError):
    """Shown to the person; nothing is saved."""


def _value(employee: Employee, name: str):
    return employee.date_of_birth if name == "date_of_birth" else getattr(employee, name)


def parse(db: Session, values: dict[str, str], employee: Employee | None = None) -> dict:
    """Checked values for the fields posted. Blank sensitive fields keep their current value
    (the form never shows them). Fields that don't apply in the employee's country (the UK-only
    ones outside the UK) are left as they are, neither checked nor required."""
    clean = {}
    country = (values.get("country") or "").strip() or (employee.country if employee is not None else UK)
    pension = (values.get("pension") or "").strip() or (employee.pension if employee is not None else "none")
    for name, (label, kind, extra) in FIELDS.items():
        if name not in values or not applies(name, country, pension):
            continue
        raw = (values.get(name) or "").strip()
        if name in SENSITIVE and not raw and employee is not None:
            continue  # unchanged
        if name in REQUIRED and not raw:
            raise EmployeeError(f"Enter the {label.lower()}.")
        if not raw:
            clean[name] = None
            continue
        if kind in ("text", "textarea", "email"):
            if len(raw) > extra:
                raise EmployeeError(f"{label}: too long ({extra} characters at most).")
            if kind == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", raw):
                raise EmployeeError(f"{label}: enter a valid email address.")
            clean[name] = raw
        elif kind == "date":
            try:
                clean[name] = dates.parse(raw, label.lower())
            except dates.DateError as exc:
                raise EmployeeError(str(exc)) from None
        elif kind == "choice":
            if raw not in extra:
                raise EmployeeError(f"Choose a {label.lower()}.")
            clean[name] = raw
        elif kind == "decimal":
            try:
                number = Decimal(raw.replace(",", "").replace("£", ""))
            except InvalidOperation:
                raise EmployeeError(f"{label}: enter a number.") from None
            if not extra[0] <= number <= extra[1]:
                raise EmployeeError(f"{label}: must be between {extra[0]} and {extra[1]:,}.")
            clean[name] = number
        elif kind == "ni":
            ni = re.sub(r"\s", "", raw).upper()
            if not NI_PATTERN.fullmatch(ni):
                raise EmployeeError("NI number: enter it like QQ 12 34 56 C.")
            clean[name] = ni
        elif kind == "iban":
            text = re.sub(r"[\s-]", "", raw).upper()
            if not re.fullmatch(r"[A-Z0-9]{4,34}", text):
                raise EmployeeError("Account number or IBAN: letters and numbers only (4 to 34), e.g. PK36SCBL0000001123456702.")
            clean[name] = text
        elif kind == "swift":
            text = re.sub(r"\s", "", raw).upper()
            if not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", text):
                raise EmployeeError("SWIFT/BIC: 8 or 11 letters and numbers, e.g. SCBLPKKX.")
            clean[name] = text
        elif kind == "ni_category":
            if not re.fullmatch(r"[A-Z]", raw.upper()):
                raise EmployeeError("NI category letter: one letter, e.g. A.")
            clean[name] = raw.upper()
        elif kind == "tax_code":
            if not re.fullmatch(r"[A-Z0-9 ]{1,12}", raw.upper()):
                raise EmployeeError("Tax code: letters and numbers only, e.g. 1257L.")
            clean[name] = raw.upper().replace(" ", "")
        elif kind == "sort_code":
            digits = re.sub(r"\D", "", raw)
            if len(digits) != 6:
                raise EmployeeError("Sort code: 6 digits, e.g. 12-34-56.")
            clean[name] = crypto.format_sort_code(digits)
        elif kind == "account":
            digits = re.sub(r"\s", "", raw)
            if not re.fullmatch(r"\d{8}", digits):
                raise EmployeeError("Account number: 8 digits.")
            clean[name] = digits
        elif kind == "employee":
            other = db.get(Employee, int(raw)) if raw.isdigit() else None
            if other is None or (employee is not None and other.id == employee.id):
                raise EmployeeError("Choose a valid line manager (another employee).")
            clean[name] = other.id
        elif kind == "user":
            account = db.get(User, int(raw)) if raw.isdigit() else None
            if account is None:
                raise EmployeeError("Choose a valid app user account.")
            clean[name] = account.id
    if "currency" in values and not clean.get("currency", "x"):
        clean["currency"] = countries.COUNTRIES[country].currency if country in countries.COUNTRIES else "GBP"
    for name, default in (("country", UK), ("engagement_type", "employee"), ("payment_method", "bank_transfer"),
                          ("pension", "none")):
        if name in clean and clean[name] is None:
            clean[name] = default
    return clean


def next_number(db: Session) -> str:
    numbers = [int(n.split("-")[-1]) for n in db.scalars(select(Employee.employee_number)) if n.split("-")[-1].isdigit()]
    return f"EMP-{(max(numbers) if numbers else 0) + 1:04d}"


def _shown(name: str, value) -> str:
    if value is None or value == "":
        return "–"
    if isinstance(value, date):
        return dates.fmt(value)
    kind = FIELDS[name][1]
    if kind == "choice":
        return FIELDS[name][2].get(value, value)
    return str(value)


def save(db: Session, values: dict[str, str], user: User, employee: Employee | None = None) -> Employee:
    """Create or update an employee, logging which fields changed (sensitive ones by name only)."""
    clean = parse(db, values, employee)
    creating = employee is None
    if creating:
        employee = Employee(employee_number=next_number(db), status="active")
        db.add(employee)
    changes = []
    for name, new in clean.items():
        old = _value(employee, name) if not creating else None
        if old == new or (isinstance(old, Decimal) and new is not None and old == new):
            continue
        if name == "date_of_birth":
            employee.date_of_birth = new
        else:
            setattr(employee, name, new)
        if name in SENSITIVE:
            changes.append(f"{FIELDS[name][0]} {'set' if old in (None, '') else 'changed' if new else 'removed'}")
        elif not creating:
            changes.append(f"{FIELDS[name][0]}: {_shown(name, old)} → {_shown(name, new)}")
    db.flush()
    if creating:
        audit.log(db, user, "create", employee, f"Added {employee.employee_number}" + (f" ({'; '.join(changes)})" if changes else ""))
    elif changes:
        audit.log(db, user, "update", employee, "; ".join(changes))
    return employee


def masked(employee: Employee) -> dict[str, str]:
    """What the employee page shows for each sensitive field until it's revealed."""
    return {
        "date_of_birth": crypto.mask_date(employee.date_of_birth),
        "national_id": crypto.mask_text(employee.national_id, 3),
        "tax_id": crypto.mask_text(employee.tax_id, 3),
        "iban": crypto.mask_account(employee.iban),
        "swift_bic": crypto.mask_text(employee.swift_bic, 3),
        "ni_number": crypto.mask_ni(employee.ni_number),
        "bank_account_name": crypto.mask_text(employee.bank_account_name, 3),
        "sort_code": crypto.mask_sort_code(employee.sort_code),
        "account_number": crypto.mask_account(employee.account_number),
        "rtw_document_ref": crypto.mask_text(employee.rtw_document_ref, 3),
    }


def revealed(employee: Employee, field: str) -> str:
    if field == "date_of_birth":
        return dates.fmt(employee.date_of_birth)
    if field == "ni_number":
        return crypto.format_ni(employee.ni_number)
    return getattr(employee, field) or ""


def archive(db: Session, employee: Employee, user: User, end_date: date | None, reason: str) -> None:
    """A leaver: archived, never deleted (see the retention rule for hard deletes)."""
    if employee.status == "leaver":
        raise EmployeeError("This employee is already a leaver.")
    employee.status = "leaver"
    employee.end_date = end_date or employee.end_date or date.today()
    employee.leaving_reason = (reason or "").strip() or employee.leaving_reason
    employee.archived_at = datetime.now(UTC)
    audit.log(db, user, "archive", employee, f"Archived as a leaver, end date {dates.fmt(employee.end_date)}")


def restore(db: Session, employee: Employee, user: User) -> None:
    employee.status, employee.archived_at = "active", None
    audit.log(db, user, "restore", employee, "Made active again")


# ---------------------------------------------------------------- reminders


@dataclass
class Reminder:
    employee: Employee
    kind: str
    due: date
    text: str

    @property
    def overdue(self) -> bool:
        return self.due < date.today()


def reminders(db: Session, today: date | None = None) -> list[Reminder]:
    """Probation ending within 30 days; right to work expiring or follow-up due within 60 days
    (or already past; UK employees only); contracts ending within 60 days. Active employees only."""
    today = today or date.today()
    found = []
    for e in db.scalars(select(Employee).where(Employee.status == "active")):
        if e.probation_end and today <= e.probation_end <= today + timedelta(days=30):
            found.append(Reminder(e, "probation", e.probation_end, "Probation ends"))
        if e.is_uk and e.rtw_expiry and e.rtw_expiry <= today + timedelta(days=60):
            found.append(Reminder(e, "rtw_expiry", e.rtw_expiry, "Right to work expires" if e.rtw_expiry >= today else "Right to work expired"))
        if e.is_uk and e.rtw_follow_up_due and e.rtw_follow_up_due <= today + timedelta(days=60):
            found.append(Reminder(e, "rtw_follow_up", e.rtw_follow_up_due, "Right-to-work follow-up check due"))
        if e.end_date and today <= e.end_date <= today + timedelta(days=60):
            found.append(Reminder(e, "contract_end", e.end_date, "Contract ends"))
    return sorted(found, key=lambda r: r.due)


# ---------------------------------------------------------------- retention and hard delete


def tax_year_end(day: date, start: tuple[int, int] = (4, 6)) -> date:
    """The last day of the tax year containing `day` (by default the UK's: 5 April)."""
    return countries.tax_year(day, start)[1]


def last_payment_date(db: Session, employee: Employee) -> date | None:
    return db.scalar(select(func.max(PayRun.payment_date)).join(Payslip, Payslip.pay_run_id == PayRun.id)
                     .where(Payslip.employee_id == employee.id))


def deletable_from(db: Session, employee: Employee) -> date | None:
    """Payroll records are kept for 3 years after the end of the tax year (of the employee's
    country) of the last payslip; the day after that, the employee may be deleted. None: no
    payslips, so no payroll hold."""
    last = last_payment_date(db, employee)
    if last is None:
        return None
    end = tax_year_end(last, countries.tax_year_start(db, employee.country))
    return date(end.year + 3, end.month, min(end.day, 28 if end.month == 2 else end.day)) + timedelta(days=1)


def hard_delete(db: Session, employee: Employee, typed_name: str, user: User, today: date | None = None) -> None:
    """Delete an archived employee and everything about them (documents, payslips, letters).
    Super admins only (hr_delete), typing the name, and only after the retention period."""
    today = today or date.today()
    if employee.status != "leaver":
        raise EmployeeError("Archive the employee as a leaver first; only leavers can be deleted.")
    if " ".join((typed_name or "").split()).casefold() != " ".join(employee.full_name.split()).casefold():
        raise EmployeeError(f"Type the employee's full name exactly ({employee.full_name}) to confirm.")
    allowed_from = deletable_from(db, employee)
    if allowed_from and today < allowed_from:
        raise EmployeeError(f"Payroll records must be kept until {dates.fmt(allowed_from - timedelta(days=1))}: "
                            f"this employee can be deleted from {dates.fmt(allowed_from)}.")
    for document in employee.documents:
        files.remove(document.stored_name)
    for letter in db.scalars(select(Letter).where(Letter.employee_id == employee.id)):
        files.remove(letter.pdf_name)
        files.remove(letter.docx_name)
    number = employee.employee_number
    for manager_of in db.scalars(select(Employee).where(Employee.line_manager_id == employee.id)):
        manager_of.line_manager_id = None
    for payslip in db.scalars(select(Payslip).where(Payslip.employee_id == employee.id)):
        db.delete(payslip)
    for letter in db.scalars(select(Letter).where(Letter.employee_id == employee.id)):
        db.delete(letter)
    db.delete(employee)
    db.flush()
    audit.log(db, user, "delete", None, f"Deleted employee {number} and their documents, payslips and letters")
