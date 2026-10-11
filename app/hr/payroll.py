"""Payroll: pay runs, payslips and their lines, totals and year-to-date figures, approval and
locking, adjustment payslips, the payslip PDF, emailing it, and the summary for the accountant.

Tax and NI figures are never calculated here: they're typed in from Basic PAYE Tools or the
payroll provider (or the local adviser outside the UK). The app adds up gross pay, deductions
and net pay (gross − deductions), keeps year-to-date totals for the tax year of the employee's
country (UK: 6 April to 5 April; Pakistan: 1 July to 30 June; see app/hr/countries.py), and
checks the net pay against the payroll software's figure when one is entered.

Every payslip is in its employee's pay currency. UK employees get the UK lines (PAYE, NI,
student loan, employer NI); everyone else gets generic ones (income tax, social security).
The summary adds up each currency separately, with a GBP equivalent at the run's exchange rates.
"""
import calendar
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.hr import audit, countries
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
SECTIONS = {"earning": EARNINGS, "deduction": DEDUCTIONS, "employer": EMPLOYER}  # UK employees
# Everyone employed outside the UK: generic lines.
GENERIC_EARNINGS = {"basic": "Basic pay", "overtime": "Overtime", "bonus": "Bonus", "commission": "Commission",
                    "allowance": "Allowance", "holiday": "Holiday pay", "other": "Other"}
GENERIC_DEDUCTIONS = {"tax": "Income tax", "social_security": "Social security", "pension": "Pension",
                      "advance": "Advance repayment", "other": "Other"}
GENERIC_EMPLOYER = {"er_social": "Employer social security", "er_pension": "Employer pension", "er_other": "Other employer cost"}
GENERIC_SECTIONS = {"earning": GENERIC_EARNINGS, "deduction": GENERIC_DEDUCTIONS, "employer": GENERIC_EMPLOYER}


PENSION_CODES = {("deduction", "pension"), ("employer", "er_pension")}


def sections_for(employee: Employee) -> dict:
    """The line types a payslip offers: the UK's for UK employees, generic ones otherwise; the
    pension lines only for someone with a pension."""
    base = SECTIONS if employee.is_uk else GENERIC_SECTIONS
    if employee.has_pension:
        return base
    return {section: {c: t for c, t in codes.items() if (section, c) not in PENSION_CODES} for section, codes in base.items()}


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


UK_TAX_YEAR = (4, 6)


def tax_year(day: date, start: tuple[int, int] = UK_TAX_YEAR) -> tuple[date, date]:
    return countries.tax_year(day, start)


def tax_year_label(day: date, start: tuple[int, int] = UK_TAX_YEAR) -> str:
    return countries.tax_year_label(day, start)


def tax_year_start(db: Session, payslip: Payslip) -> tuple[int, int]:
    return countries.tax_year_start(db, payslip.employee.country)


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
    social_security: Decimal = ZERO
    employer_social: Decimal = ZERO

    def rows(self, uk: bool, pension: bool = False) -> list[tuple[str, Decimal]]:
        """What the payslip shows: the UK's figures, or the generic ones (pension rows only with a pension)."""
        if uk:
            found = [("Gross pay", self.gross), ("Taxable pay", self.taxable), ("Tax", self.tax), ("Employee NI", self.ni),
                     ("Employee pension", self.pension), ("Student loan", self.student_loan),
                     ("Employer NI", self.employer_ni), ("Employer pension", self.employer_pension)]
        else:
            found = [("Gross pay", self.gross), ("Income tax", self.tax), ("Social security", self.social_security),
                     ("Pension", self.pension), ("Net pay", self.net), ("Employer social security", self.employer_social),
                     ("Employer pension", self.employer_pension)]
        return [(label, value) for label, value in found if pension or "ension" not in label]


def year_to_date(db: Session, payslip: Payslip) -> YearToDate:
    """This tax year (of the employee's country) up to and including this payslip: every locked
    payslip (and adjustment) paid on or before it, plus this one. Taxable pay is gross pay, less
    the employee's pension under a net pay arrangement (UK)."""
    paid = payslip.pay_run.payment_date
    start, _ = tax_year(paid, tax_year_start(db, payslip))
    rows = db.scalars(select(Payslip).join(PayRun).where(
        Payslip.employee_id == payslip.employee_id, Payslip.status == "locked",
        PayRun.payment_date >= start, PayRun.payment_date <= paid)).all()
    slips = {s.id: s for s in rows if not (s.pay_run.payment_date == paid and s.id > payslip.id)}
    slips[payslip.id] = payslip
    net_pay_arrangement = payslip.employee.is_uk and payslip.employee.has_pension and payslip.employee.pension_relief == "net_pay"
    sums = dict.fromkeys(("gross", "taxable", "tax", "ni", "pension", "student_loan", "employer_ni", "employer_pension", "net",
                          "social_security", "employer_social"), ZERO)
    for slip in slips.values():
        t = totals(slip)
        pension = t.code("deduction", "pension")
        sums["gross"] += t.gross
        sums["taxable"] += t.gross - (pension if net_pay_arrangement else ZERO)
        sums["tax"] += t.code("deduction", "paye") + t.code("deduction", "tax")
        sums["social_security"] += t.code("deduction", "social_security")
        sums["employer_social"] += t.code("employer", "er_social")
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
        found.append(f"net pay {countries.money(payslip.currency, t.net)} differs from the payroll software's "
                     f"{countries.money(payslip.currency, money(payslip.expected_net))}")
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
    if not employee.is_uk:
        # Contractors are paid gross; employees get an income tax line to fill in.
        lines = [("earning", "basic", GENERIC_EARNINGS["basic"], basic)]
        if employee.engagement_type != "contractor":
            lines.append(("deduction", "tax", GENERIC_DEDUCTIONS["tax"], ZERO))
        if employee.has_pension and employee.pension_employee_pct:
            lines.append(("deduction", "pension", GENERIC_DEDUCTIONS["pension"], money(basic * employee.pension_employee_pct / 100)))
        if employee.has_pension and employee.pension_employer_pct:
            lines.append(("employer", "er_pension", GENERIC_EMPLOYER["er_pension"], money(basic * employee.pension_employer_pct / 100)))
        return lines
    lines = [("earning", "basic", EARNINGS["basic"], basic),
             ("deduction", "paye", DEDUCTIONS["paye"], ZERO), ("deduction", "ni", DEDUCTIONS["ni"], ZERO)]
    if employee.has_pension and employee.pension_employee_pct:
        lines.append(("deduction", "pension", DEDUCTIONS["pension"], money(basic * employee.pension_employee_pct / 100)))
    if employee.student_loan not in (None, "none"):
        lines.append(("deduction", "student_loan", DEDUCTIONS["student_loan"], ZERO))
    lines.append(("employer", "er_ni", EMPLOYER["er_ni"], ZERO))
    if employee.has_pension and employee.pension_employer_pct:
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
        uk = employee.is_uk
        payslip = Payslip(employee=employee, kind="regular", status="draft", currency=employee.currency or "GBP",
                          tax_code=employee.tax_code if uk else None, ni_category=employee.ni_category if uk else None)
        same = before is not None and before.currency == payslip.currency and all(
            l.code in sections_for(employee).get(l.section, {}) for l in before.lines)
        source = [(l.section, l.code, l.label, money(l.amount)) for l in before.lines] if same else _default_lines(employee)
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
    allowed = sections_for(payslip.employee)
    lines = []
    for n, (section, code, label, amount) in enumerate(zip(sections, codes, labels, amounts)):
        if not (amount or "").strip():
            continue
        if section not in allowed or code not in allowed[section]:
            raise PayrollError("Choose a valid type for every line.")
        try:
            value = money(Decimal(_amount_text(amount)))
        except InvalidOperation:
            raise PayrollError(f"“{amount}” isn't an amount.") from None
        if value < 0 and payslip.kind != "adjustment":
            raise PayrollError("Amounts can't be negative (corrections go on an adjustment payslip).")
        text = (label or "").strip() or allowed[section][code]
        if len(text) > 100:
            raise PayrollError("Line labels must be 100 characters or fewer.")
        lines.append(PayslipLine(section=section, code=code, label=text, amount=value, position=n))
    payslip.lines = lines
    for name in ("tax_code", "ni_category", "notes"):
        if name in form and (name == "notes" or payslip.employee.is_uk):
            value = (form[name][0] or "").strip()
            setattr(payslip, name, (value.upper() if name != "notes" else value) or None)
    if "expected_net" in form:
        raw = (form["expected_net"][0] or "").strip()
        try:
            payslip.expected_net = money(Decimal(_amount_text(raw))) if raw else None
        except InvalidOperation:
            raise PayrollError("The payroll software's net pay must be an amount.") from None
    db.flush()
    audit.log(db, user, "payslip_update", payslip.employee, f"Edited the {payslip.pay_run.label} payslip")


def _amount_text(text: str) -> str:
    """1,234.50 from "£1,234.50", "PKR 150,000" or "€ 99" (symbols and codes dropped)."""
    return re.sub(r"[^\d.\-]", "", text or "")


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
                         status="draft", currency=original.currency, tax_code=original.tax_code, ni_category=original.ni_category)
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
        company=get_profile(db), logo=_logo_data_uri(), fonts=FONTS.as_uri(),
        tax_year=tax_year_label(payslip.pay_run.payment_date, tax_year_start(db, payslip)),
        fmt=dates.fmt, ni=_format_ni(payslip.employee.ni_number), money=lambda v: countries.money(payslip.currency, v),
        country=countries.name(payslip.employee.country))
    return HTML(string=html).write_pdf()


def _format_ni(value):
    from app.hr.crypto import format_ni
    return format_ni(value)


def file_name(payslip: Payslip) -> str:
    kind = " adjustment" if payslip.kind == "adjustment" else ""
    return f"Payslip {payslip.employee.employee_number} {payslip.pay_run.label}{kind}.pdf".replace("/", "-")


def email(db: Session, payslip: Payslip, user: User) -> str:
    """Email the payslip PDF (a normal, unprotected attachment) to the employee (dev and staging
    redirect as usual). Returns the address."""
    from app.services import email as mail
    from app.services.company import get_profile

    employee = payslip.employee
    if not payslip.locked:
        raise PayrollError("Approve the payslip before emailing it.")
    if not employee.email:
        raise PayrollError(f"{employee.display_name} has no email address.")
    data = pdf(db, payslip)
    company = get_profile(db)
    message = mail.build_message(employee.email, f"Your payslip for {payslip.pay_run.label}", "payslip", {
        "name": employee.preferred_name or employee.first_name, "period": payslip.pay_run.label,
        "company": company.trading_name or company.legal_name or "us"})
    message.add_attachment(data, maintype="application", subtype="pdf", filename=file_name(payslip))
    mail.send(message)
    payslip.emailed_at, payslip.emailed_to, payslip.emailed_protected = datetime.now(UTC), employee.email, False
    audit.log(db, user, "payslip_email", employee, f"Emailed the {payslip.pay_run.label} payslip")
    return employee.email


# ---------------------------------------------------------------- summary for the accountant

# Text columns first, then amounts (each in the payslip's own currency). UK and generic lines
# share a column: Tax = PAYE or income tax; NI / social security; employer NI / social security.
TEXT_COLUMNS = [("number", "Employee number"), ("name", "Name"), ("kind", "Type"), ("status", "Status"), ("currency", "Currency")]
AMOUNT_COLUMNS = [("gross", "Gross pay"), ("tax", "Tax"), ("ni", "NI / social security"), ("pension", "Employee pension"),
                  ("student_loan", "Student loan"), ("other", "Other deductions"), ("net", "Net pay"),
                  ("er_ni", "Employer NI / social security"), ("er_pension", "Employer pension"), ("cost", "Total employer cost")]
SUMMARY_COLUMNS = TEXT_COLUMNS + AMOUNT_COLUMNS
GBP_COLUMNS = ("gross", "net", "cost")


def amount_columns(run: PayRun) -> list[tuple[str, str]]:
    """The summary's amount columns: the pension ones only if someone in the run has a pension
    (or a pension line)."""
    pension = any(p.employee.has_pension or any((l.section, l.code) in PENSION_CODES for l in p.lines) for p in run.payslips)
    return [c for c in AMOUNT_COLUMNS if pension or c[0] not in ("pension", "er_pension")]


@dataclass
class Summary:
    rows: list[dict]
    totals: dict[str, dict]  # currency -> {column: amount}
    rates: dict[str, Decimal]  # currency -> how many of it make 1 GBP (this run's rates)
    gbp: dict | None  # GBP equivalents of GBP_COLUMNS, across every currency; None if a rate is missing
    missing_rates: list[str]


def rates(run: PayRun) -> dict[str, Decimal]:
    try:
        return {code: Decimal(str(value)) for code, value in json.loads(run.fx_rates or "{}").items() if Decimal(str(value)) > 0}
    except (ValueError, InvalidOperation):
        return {}


def set_rates(db: Session, run: PayRun, posted: dict[str, str], user: User) -> None:
    """The exchange rates for this run's GBP equivalent: 1 GBP = this many of each currency."""
    found = {}
    for code, raw in posted.items():
        raw = (raw or "").strip()
        if not raw:
            continue
        if code not in countries.CURRENCIES or code == "GBP":
            raise PayrollError("Unknown currency.")
        try:
            value = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            raise PayrollError(f"The {code} rate must be a number (how many {code} make 1 GBP).") from None
        if not Decimal("0") < value < Decimal("1000000"):
            raise PayrollError(f"The {code} rate must be above zero.")
        found[code] = str(value)
    run.fx_rates = json.dumps(found) if found else None
    audit.log(db, user, "payroll_rates", None, f"Set the exchange rates for {run.label}: "
              + (", ".join(f"1 GBP = {v} {k}" for k, v in found.items()) or "none"))


def summary(run: PayRun) -> Summary:
    rows = []
    for payslip in run.payslips:
        t = totals(payslip)
        named = {"paye", "tax", "ni", "social_security", "pension", "student_loan"}
        rows.append({"payslip": payslip, "number": payslip.employee.employee_number, "name": payslip.employee.full_name,
                     "kind": "Adjustment" if payslip.kind == "adjustment" else "Regular", "status": payslip.status.title(),
                     "currency": payslip.currency or "GBP", "gross": t.gross,
                     "tax": t.code("deduction", "paye") + t.code("deduction", "tax"),
                     "ni": t.code("deduction", "ni") + t.code("deduction", "social_security"),
                     "pension": t.code("deduction", "pension"), "student_loan": t.code("deduction", "student_loan"),
                     "other": t.deductions - sum((t.code("deduction", c) for c in named), ZERO), "net": t.net,
                     "er_ni": t.code("employer", "er_ni") + t.code("employer", "er_social"),
                     "er_pension": t.code("employer", "er_pension"), "cost": t.gross + t.employer})
    by_currency: dict[str, dict] = {}
    for row in rows:
        bucket = by_currency.setdefault(row["currency"], dict.fromkeys((k for k, _ in AMOUNT_COLUMNS), ZERO))
        for key, _ in AMOUNT_COLUMNS:
            bucket[key] += row[key]
    run_rates = rates(run)
    missing = sorted(code for code in by_currency if code != "GBP" and code not in run_rates)
    gbp = None
    if not missing:
        gbp = {key: money(sum((amounts[key] / (Decimal(1) if code == "GBP" else run_rates[code])
                               for code, amounts in by_currency.items()), ZERO)) for key in GBP_COLUMNS}
    order = sorted(by_currency, key=lambda code: (code != "GBP", code))
    return Summary(rows, {code: by_currency[code] for code in order}, run_rates, gbp, missing)
