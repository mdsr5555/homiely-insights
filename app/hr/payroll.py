"""Payroll: pay runs, payslips and their lines, totals and year-to-date figures, approval and
locking, adjustment payslips, the payslip PDF, emailing it, and the summary for the accountant.

Tax and NI figures are never calculated here: they're typed in from Basic PAYE Tools or the
payroll provider. The app adds up gross pay, deductions and net pay (gross − deductions), keeps
year-to-date totals for the UK tax year (6 April to 5 April), and checks the net pay against
the payroll software's figure when one is entered.
"""
import calendar
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.hr import audit
from app.hr.models import Employee, PayRun, Payslip, PayslipLine
from app.models import User
from app.services import dates

ZERO = Decimal("0")
EARNINGS = {"basic": "Basic pay", "overtime": "Overtime", "bonus": "Bonus", "commission": "Commission",
            "holiday": "Holiday pay", "ssp": "Statutory sick pay", "smp": "Statutory maternity pay",
            "spp": "Statutory paternity pay", "other": "Other"}
DEDUCTIONS = {"paye": "Income tax (PAYE)", "ni": "Employee NI", "pension": "Employee pension",
              "student_loan": "Student loan", "other": "Other"}
EMPLOYER = {"er_ni": "Employer NI", "er_pension": "Employer pension"}
SECTIONS = {"earning": EARNINGS, "deduction": DEDUCTIONS, "employer": EMPLOYER}


class PayrollError(ValueError):
    """Shown to the person; nothing is saved."""


def money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- totals and year to date


@dataclass
class Totals:
    gross: Decimal
    deductions: Decimal
    net: Decimal
    employer: Decimal
    by_code: dict

    def code(self, section: str, code: str) -> Decimal:
        return self.by_code.get((section, code), ZERO)


def totals(payslip: Payslip) -> Totals:
    by_code: dict = {}
    for line in payslip.lines:
        key = (line.section, line.code)
        by_code[key] = by_code.get(key, ZERO) + money(line.amount)
    gross = sum((money(l.amount) for l in payslip.lines if l.section == "earning"), ZERO)
    deductions = sum((money(l.amount) for l in payslip.lines if l.section == "deduction"), ZERO)
    employer = sum((money(l.amount) for l in payslip.lines if l.section == "employer"), ZERO)
    return Totals(gross, deductions, gross - deductions, employer, by_code)


def tax_year(day: date) -> tuple[date, date]:
    start = date(day.year if day >= date(day.year, 4, 6) else day.year - 1, 4, 6)
    return start, date(start.year + 1, 4, 5)


def tax_year_label(day: date) -> str:
    start, end = tax_year(day)
    return f"{start.year}/{str(end.year)[-2:]}"


@dataclass
class YearToDate:
    gross: Decimal
    taxable: Decimal
    tax: Decimal
    ni: Decimal
    pension: Decimal
    student_loan: Decimal
    employer_ni: Decimal
    employer_pension: Decimal
    net: Decimal


def year_to_date(db: Session, payslip: Payslip) -> YearToDate:
    """This tax year up to and including this payslip: every locked payslip (and adjustment)
    paid on or before it, plus this one. Taxable pay is gross pay, less the employee's pension
    under a net pay arrangement."""
    paid = payslip.pay_run.payment_date
    start, _ = tax_year(paid)
    rows = db.scalars(select(Payslip).join(PayRun).where(
        Payslip.employee_id == payslip.employee_id, Payslip.status == "locked",
        PayRun.payment_date >= start, PayRun.payment_date <= paid)).all()
    slips = {s.id: s for s in rows if not (s.pay_run.payment_date == paid and s.id > payslip.id)}
    slips[payslip.id] = payslip
    net_pay_arrangement = payslip.employee.pension_relief == "net_pay"
    sums = dict.fromkeys(("gross", "taxable", "tax", "ni", "pension", "student_loan", "employer_ni", "employer_pension", "net"), ZERO)
    for slip in slips.values():
        t = totals(slip)
        pension = t.code("deduction", "pension")
        sums["gross"] += t.gross
        sums["taxable"] += t.gross - (pension if net_pay_arrangement else ZERO)
        sums["tax"] += t.code("deduction", "paye")
        sums["ni"] += t.code("deduction", "ni")
        sums["pension"] += pension
        sums["student_loan"] += t.code("deduction", "student_loan")
        sums["employer_ni"] += t.code("employer", "er_ni")
        sums["employer_pension"] += t.code("employer", "er_pension")
        sums["net"] += t.net
    return YearToDate(**sums)


def problems(payslip: Payslip) -> list[str]:
    """What stops a payslip being approved."""
    t = totals(payslip)
    found = []
    if payslip.kind == "regular":
        if not any(l.section == "earning" for l in payslip.lines):
            found.append("no earnings")
        if any(money(l.amount) < 0 for l in payslip.lines):
            found.append("negative amounts (use an adjustment payslip)")
        if t.net < 0:
            found.append("net pay below zero")
    if t.gross - t.deductions != t.net:  # the arithmetic check, kept explicit
        found.append("gross − deductions ≠ net")
    if payslip.expected_net is not None and money(payslip.expected_net) != t.net:
        found.append(f"net pay £{t.net:,.2f} differs from the payroll software's £{money(payslip.expected_net):,.2f}")
    return found


# ---------------------------------------------------------------- pay runs


def period_for(frequency: str, start: date) -> tuple[date, date, str]:
    if frequency == "monthly":
        first = start.replace(day=1)
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        return first, last, first.strftime("%B %Y")
    end = start + timedelta(days=6)
    week = (start - tax_year(start)[0]).days // 7 + 1
    return start, end, f"Week {week} {tax_year_label(start)} ({start:%d/%m} – {end:%d/%m/%Y})"


def _default_lines(employee: Employee) -> list[tuple[str, str, str, Decimal]]:
    monthly = employee.pay_frequency == "monthly"
    if employee.pay_type == "hourly":
        weekly_pay = money(employee.hourly_rate) * Decimal(employee.hours_per_week or 0)
        basic = money(weekly_pay * 52 / 12) if monthly else money(weekly_pay)
    else:
        basic = money(Decimal(employee.annual_salary or 0) / (12 if monthly else 52))
    lines = [("earning", "basic", EARNINGS["basic"], basic),
             ("deduction", "paye", DEDUCTIONS["paye"], ZERO), ("deduction", "ni", DEDUCTIONS["ni"], ZERO)]
    if employee.pension_employee_pct:
        lines.append(("deduction", "pension", DEDUCTIONS["pension"], money(basic * employee.pension_employee_pct / 100)))
    if employee.student_loan not in (None, "none"):
        lines.append(("deduction", "student_loan", DEDUCTIONS["student_loan"], ZERO))
    lines.append(("employer", "er_ni", EMPLOYER["er_ni"], ZERO))
    if employee.pension_employer_pct:
        lines.append(("employer", "er_pension", EMPLOYER["er_pension"], money(basic * employee.pension_employer_pct / 100)))
    return lines


def previous_payslip(db: Session, employee: Employee) -> Payslip | None:
    return db.scalar(select(Payslip).join(PayRun).where(Payslip.employee_id == employee.id, Payslip.kind == "regular")
                     .order_by(PayRun.payment_date.desc(), Payslip.id.desc()).limit(1))


def create_run(db: Session, frequency: str, start: date, payment_date: date, user: User) -> PayRun:
    """A draft pay run with a payslip for each active employee paid at this frequency, pre-filled
    from their last payslip (or from their pay details for a first payslip)."""
    if frequency not in ("monthly", "weekly"):
        raise PayrollError("Choose monthly or weekly.")
    first, last, label = period_for(frequency, start)
    if db.scalar(select(PayRun).where(PayRun.frequency == frequency, PayRun.period_start == first)):
        raise PayrollError(f"There's already a {frequency} pay run for {label}.")
    run = PayRun(label=label, frequency=frequency, period_start=first, period_end=last, payment_date=payment_date,
                 status="draft", created_by=user.name or user.email)
    db.add(run)
    employees = db.scalars(select(Employee).where(Employee.status == "active", Employee.pay_frequency == frequency)
                           .order_by(Employee.last_name, Employee.first_name))
    for employee in employees:
        if (employee.start_date and employee.start_date > last) or (employee.end_date and employee.end_date < first):
            continue
        before = previous_payslip(db, employee)
        payslip = Payslip(employee=employee, kind="regular", status="draft", tax_code=employee.tax_code,
                          ni_category=employee.ni_category)
        source = [(l.section, l.code, l.label, money(l.amount)) for l in before.lines] if before else _default_lines(employee)
        payslip.lines = [PayslipLine(section=s, code=c, label=lbl, amount=a, position=n) for n, (s, c, lbl, a) in enumerate(source)]
        run.payslips.append(payslip)
    db.flush()
    audit.log(db, user, "payroll_create", None, f"Created pay run {label} ({len(run.payslips)} payslips)")
    return run


def save_lines(db: Session, payslip: Payslip, form: dict[str, list[str]], user: User) -> None:
    """Replace a draft payslip's lines with the posted ones (section, code, label, amount)."""
    if payslip.locked:
        raise PayrollError("This payslip is approved and locked: make an adjustment payslip to correct it.")
    sections, codes, labels, amounts = (form.get(k, []) for k in ("line_section", "line_code", "line_label", "line_amount"))
    lines = []
    for n, (section, code, label, amount) in enumerate(zip(sections, codes, labels, amounts)):
        if not (amount or "").strip():
            continue
        if section not in SECTIONS or code not in SECTIONS[section]:
            raise PayrollError("Choose a valid type for every line.")
        try:
            value = money(Decimal(amount.replace(",", "").replace("£", "")))
        except InvalidOperation:
            raise PayrollError(f"“{amount}” isn't an amount.") from None
        if value < 0 and payslip.kind != "adjustment":
            raise PayrollError("Amounts can't be negative (corrections go on an adjustment payslip).")
        text = (label or "").strip() or SECTIONS[section][code]
        if len(text) > 100:
            raise PayrollError("Line labels must be 100 characters or fewer.")
        lines.append(PayslipLine(section=section, code=code, label=text, amount=value, position=n))
    payslip.lines = lines
    for name in ("tax_code", "ni_category", "notes"):
        if name in form:
            value = (form[name][0] or "").strip()
            setattr(payslip, name, (value.upper() if name != "notes" else value) or None)
    if "expected_net" in form:
        raw = (form["expected_net"][0] or "").strip()
        try:
            payslip.expected_net = money(Decimal(raw.replace(",", "").replace("£", ""))) if raw else None
        except InvalidOperation:
            raise PayrollError("The payroll software's net pay must be an amount.") from None
    db.flush()
    audit.log(db, user, "payslip_update", payslip.employee, f"Edited the {payslip.pay_run.label} payslip")


def _lock(payslip: Payslip, user: User) -> None:
    t = totals(payslip)
    payslip.gross, payslip.deductions, payslip.net = t.gross, t.deductions, t.net
    payslip.status, payslip.locked_at, payslip.locked_by = "locked", datetime.now(UTC), user.name or user.email


def approve_run(db: Session, run: PayRun, user: User) -> None:
    """Check every payslip, then lock them all and the run. Nothing is locked if any fails."""
    if run.status == "approved":
        raise PayrollError("This pay run is already approved.")
    issues = [f"{p.employee.display_name}: {', '.join(problems(p))}" for p in run.payslips
              if p.kind == "regular" and p.status == "draft" and problems(p)]
    if issues:
        raise PayrollError("Not approved: " + "; ".join(issues) + ".")
    for payslip in run.payslips:
        if payslip.kind == "regular" and payslip.status == "draft":
            _lock(payslip, user)
    run.status, run.approved_by, run.approved_at = "approved", user.name or user.email, datetime.now(UTC)
    audit.log(db, user, "payroll_approve", None, f"Approved and locked pay run {run.label}")


def remove_payslip(db: Session, payslip: Payslip, user: User) -> None:
    if payslip.locked:
        raise PayrollError("Locked payslips can't be removed.")
    audit.log(db, user, "payslip_remove", payslip.employee, f"Removed from pay run {payslip.pay_run.label}")
    db.delete(payslip)


def adjust(db: Session, original: Payslip, user: User) -> Payslip:
    """A draft adjustment payslip for a locked one (same pay period); approve it to lock it."""
    if not original.locked:
        raise PayrollError("Edit the draft payslip instead; adjustments are for locked payslips.")
    adjustment = Payslip(pay_run=original.pay_run, employee=original.employee, kind="adjustment", adjusts=original,
                         status="draft", tax_code=original.tax_code, ni_category=original.ni_category)
    db.add(adjustment)
    db.flush()
    audit.log(db, user, "payslip_adjust", original.employee, f"Started an adjustment to the {original.pay_run.label} payslip")
    return adjustment


def approve_adjustment(db: Session, adjustment: Payslip, user: User) -> None:
    if adjustment.kind != "adjustment" or adjustment.locked:
        raise PayrollError("Only a draft adjustment payslip can be approved here.")
    if not adjustment.lines:
        raise PayrollError("Add the correcting lines first.")
    issues = problems(adjustment)
    if issues:
        raise PayrollError("Not approved: " + ", ".join(issues) + ".")
    _lock(adjustment, user)
    audit.log(db, user, "payslip_approve", adjustment.employee, f"Approved an adjustment to {adjustment.pay_run.label}")


# ---------------------------------------------------------------- PDF and email


def pdf(db: Session, payslip: Payslip) -> bytes:
    from weasyprint import HTML

    from app.services.agreement import FONTS, _logo_data_uri
    from app.services.company import get_profile
    from app.templating import templates

    html = templates.env.get_template("hr/payslip_pdf.html").render(
        p=payslip, e=payslip.employee, run=payslip.pay_run, t=totals(payslip), ytd=year_to_date(db, payslip),
        company=get_profile(db), logo=_logo_data_uri(), fonts=FONTS.as_uri(), tax_year=tax_year_label(payslip.pay_run.payment_date),
        fmt=dates.fmt, ni=_format_ni(payslip.employee.ni_number))
    return HTML(string=html).write_pdf()


def _format_ni(value):
    from app.hr.crypto import format_ni
    return format_ni(value)


def protect(data: bytes, password: str) -> bytes:
    """The same PDF, opening only with `password` (AES-256)."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    writer.encrypt(user_password=password, owner_password=None, algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def file_name(payslip: Payslip) -> str:
    kind = " adjustment" if payslip.kind == "adjustment" else ""
    return f"Payslip {payslip.employee.employee_number} {payslip.pay_run.label}{kind}.pdf".replace("/", "-")


def email(db: Session, payslip: Payslip, user: User, password: str = "") -> str:
    """Email the payslip PDF to the employee (dev and staging redirect as usual). Returns the address."""
    from app.services import email as mail
    from app.services.company import get_profile

    employee = payslip.employee
    if not payslip.locked:
        raise PayrollError("Approve the payslip before emailing it.")
    if not employee.email:
        raise PayrollError(f"{employee.display_name} has no email address.")
    if password and len(password) < 8:
        raise PayrollError("Use a password of at least 8 characters (tell the employee separately, never by email).")
    data = pdf(db, payslip)
    if password:
        data = protect(data, password)
    company = get_profile(db)
    message = mail.build_message(employee.email, f"Your payslip for {payslip.pay_run.label}", "payslip", {
        "name": employee.preferred_name or employee.first_name, "period": payslip.pay_run.label,
        "company": company.trading_name or company.legal_name or "us", "protected": bool(password)})
    message.add_attachment(data, maintype="application", subtype="pdf", filename=file_name(payslip))
    mail.send(message)
    payslip.emailed_at, payslip.emailed_to, payslip.emailed_protected = datetime.now(UTC), employee.email, bool(password)
    audit.log(db, user, "payslip_email", employee,
              f"Emailed the {payslip.pay_run.label} payslip{' (password-protected)' if password else ''}")
    return employee.email


# ---------------------------------------------------------------- summary for the accountant

SUMMARY_COLUMNS = [("number", "Employee number"), ("name", "Name"), ("kind", "Type"), ("status", "Status"),
                   ("gross", "Gross pay"), ("paye", "PAYE"), ("ni", "Employee NI"), ("pension", "Employee pension"),
                   ("student_loan", "Student loan"), ("other", "Other deductions"), ("net", "Net pay"),
                   ("er_ni", "Employer NI"), ("er_pension", "Employer pension"), ("cost", "Total employer cost")]


def summary(run: PayRun) -> tuple[list[dict], dict]:
    rows = []
    for payslip in run.payslips:
        t = totals(payslip)
        rows.append({"payslip": payslip, "number": payslip.employee.employee_number, "name": payslip.employee.full_name,
                     "kind": "Adjustment" if payslip.kind == "adjustment" else "Regular", "status": payslip.status.title(),
                     "gross": t.gross, "paye": t.code("deduction", "paye"), "ni": t.code("deduction", "ni"),
                     "pension": t.code("deduction", "pension"), "student_loan": t.code("deduction", "student_loan"),
                     "other": t.code("deduction", "other"), "net": t.net, "er_ni": t.code("employer", "er_ni"),
                     "er_pension": t.code("employer", "er_pension"), "cost": t.gross + t.employer})
    total = {key: sum((r[key] for r in rows), ZERO) for key, _ in SUMMARY_COLUMNS if key not in ("number", "name", "kind", "status")}
    return rows, total
