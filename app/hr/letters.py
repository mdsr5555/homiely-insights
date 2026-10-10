"""Employer letters: the templates (Templates page → HR letters, versioned), filling one in for an
employee, the PDF and Word files on company letterhead with the authorised signatory, a unique
reference, and the log of issued letters.

Template text: one paragraph per line, with placeholders:
  {name} {first_name} {job_title} {department} {start_date} {end_date} {contract_type}
  {hours_per_week} {salary} {company} {purpose_sentence} {leaving_reason} {employee_number}
  {employed} {employment} {deductions} {country}
Letters adapt to where the person works: {salary} is in their pay currency, {employed} and
{employment} say "engaged" and "engagement" for contractors, and {deductions} names National
Insurance only for UK employees.
"""
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.hr import audit, countries, files
from app.hr.models import CONTRACT_TYPES, Employee, Letter, LetterTemplate
from app.models import User
from app.services import dates

PLACEHOLDERS = ("name", "first_name", "job_title", "department", "start_date", "end_date", "contract_type",
                "hours_per_week", "salary", "company", "purpose_sentence", "leaving_reason", "employee_number",
                "employed", "employment", "deductions", "country")
# key -> (title, default body, default salary sentence or None when the letter never shows salary)
TEMPLATES = {
    "employment": ("Employment confirmation", (
        "We confirm that {name} is {employed} by {company} as {job_title}, and has been since {start_date}.\n"
        "The {employment} is {contract_type}, working {hours_per_week} hours a week.\n"
        "{purpose_sentence}"
    ), "Their current gross salary is {salary}."),
    "salary": ("Salary confirmation", (
        "We confirm that {name} is {employed} by {company} as {job_title}, and has been since {start_date}.\n"
        "{purpose_sentence}"
    ), "Their current gross salary is {salary}, before tax and {deductions}."),
    "reference": ("Reference letter", (
        "{name} has been {employed} by {company} as {job_title} since {start_date}{end_date_clause}.\n"
        "During this time {first_name} has worked {contract_type}, {hours_per_week} hours a week.\n"
        "This reference is given in good faith and is accurate to the best of our knowledge. {purpose_sentence}"
    ), "Their gross salary is {salary}."),
    "leaver": ("Leaver / end-of-employment confirmation", (
        "We confirm that {name} was {employed} by {company} as {job_title} from {start_date} until {end_date}.\n"
        "{first_name}'s {employment} ended on {end_date}.\n"
        "{purpose_sentence}"
    ), "Their final gross salary was {salary}."),
}
ALLOWED = set(PLACEHOLDERS) | {"end_date_clause"}


class LetterError(ValueError):
    """Shown to the person; nothing is saved."""


@dataclass(frozen=True)
class Template:
    key: str
    title: str
    body: str
    salary_sentence: str
    version: int  # 0: the standard wording


def current(db: Session, key: str) -> Template:
    title, body, salary = TEMPLATES[key]
    row = db.scalar(select(LetterTemplate).where(LetterTemplate.key == key).order_by(LetterTemplate.version.desc()).limit(1))
    if row is None:
        return Template(key, title, body, salary or "", 0)
    return Template(key, title, row.body, row.salary_sentence or "", row.version)


def history(db: Session, key: str) -> list[LetterTemplate]:
    return list(db.scalars(select(LetterTemplate).where(LetterTemplate.key == key).order_by(LetterTemplate.version.desc())))


def _check(text: str, label: str) -> str:
    text = "\n".join(line.rstrip() for line in (text or "").strip().splitlines())
    if len(text) > 5000:
        raise LetterError(f"{label}: too long (5,000 characters at most).")
    unknown = sorted(set(re.findall(r"\{(\w+)\}", text)) - ALLOWED)
    if unknown:
        raise LetterError(f"{label}: unknown {', '.join('{' + u + '}' for u in unknown)} "
                          f"(you can use {', '.join('{' + p + '}' for p in PLACEHOLDERS)}).")
    return text


def save_template(db: Session, key: str, body: str, salary_sentence: str, user: User) -> Template:
    if key not in TEMPLATES:
        raise LetterError("Unknown letter template.")
    title = TEMPLATES[key][0]
    body = _check(body, title)
    if not body:
        raise LetterError(f"{title}: write the letter's text.")
    salary_sentence = _check(salary_sentence, f"{title} salary sentence")
    version = (db.scalar(select(func.max(LetterTemplate.version)).where(LetterTemplate.key == key)) or 0) + 1
    db.add(LetterTemplate(key=key, version=version, body=body, salary_sentence=salary_sentence or None,
                          created_by=user.name or user.email))
    db.flush()
    return current(db, key)


# ---------------------------------------------------------------- filling a letter in


def salary_text(employee: Employee) -> str:
    """In the employee's pay currency: £26,000.00 a year, PKR 1,800,000.00 a year, €15.00 an hour."""
    if employee.pay_type == "hourly" and employee.hourly_rate:
        return f"{countries.money(employee.currency, employee.hourly_rate)} an hour"
    if employee.annual_salary:
        return f"{countries.money(employee.currency, employee.annual_salary)} a year"
    return "not recorded"


def values_for(employee: Employee, company_name: str, purpose: str) -> dict[str, str]:
    contract = CONTRACT_TYPES.get(employee.contract_type or "", "").lower() or "employment"
    hours = f"{Decimal(employee.hours_per_week).normalize():f}" if employee.hours_per_week is not None else "the agreed"
    purpose = (purpose or "").strip()
    first = employee.preferred_name or employee.first_name
    return {
        "name": employee.full_name, "first_name": first, "job_title": employee.job_title or "an employee",
        "department": employee.department or "", "start_date": dates.fmt(employee.start_date) or "the start of their employment",
        "end_date": dates.fmt(employee.end_date) or "the present", "contract_type": contract, "hours_per_week": hours,
        "salary": salary_text(employee), "company": company_name, "leaving_reason": employee.leaving_reason or "",
        "employee_number": employee.employee_number,
        "purpose_sentence": f"This letter is provided at {first}'s request in connection with {purpose}." if purpose
        else f"This letter is provided at {first}'s request.",
        "end_date_clause": f" until {dates.fmt(employee.end_date)}" if employee.end_date else "",
        "employed": "engaged" if employee.engagement_type == "contractor" else "employed",
        "employment": "engagement" if employee.engagement_type == "contractor" else "employment",
        "deductions": "National Insurance" if employee.is_uk else "other statutory deductions",
        "country": countries.name(employee.country),
    }


@dataclass
class Document:
    reference: str
    date: date
    title: str
    addressee: list[str]
    paragraphs: list[str]
    signatory_name: str
    signatory_title: str
    company: object


def compose(db: Session, employee: Employee, key: str, include_salary: bool, addressee: str, purpose: str,
            reference: str, template: Template | None = None, on: date | None = None) -> Document:
    from app.services.company import get_profile

    if key not in TEMPLATES:
        raise LetterError("Choose a letter template.")
    company = get_profile(db)
    if not (company.legal_name and company.signatory_name):
        raise LetterError("Fill in the Company profile (legal name and authorised signatory) first: Settings → Company profile.")
    if len((addressee or "")) > 1000 or len(purpose or "") > 300:
        raise LetterError("The addressee or purpose is too long.")
    template = template or current(db, key)
    values = values_for(employee, company.legal_name, purpose)
    lines = [line for line in template.body.splitlines() if line.strip()]
    if (include_salary or key == "salary") and template.salary_sentence:
        lines.insert(min(1, len(lines)), template.salary_sentence)
    fill = lambda text: re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)  # noqa: E731
    paragraphs = [fill(line).strip() for line in lines if fill(line).strip()]
    to = [line.strip() for line in (addressee or "").splitlines() if line.strip()] or ["To whom it may concern"]
    return Document(reference, on or date.today(), template.title, to, paragraphs, company.signatory_name,
                    company.signatory_title or "", company)


def html(doc: Document) -> str:
    from app.services.agreement import FONTS, _logo_data_uri
    from app.templating import templates

    return templates.env.get_template("hr/letter_pdf.html").render(doc=doc, logo=_logo_data_uri(), fonts=FONTS.as_uri(),
                                                                   fmt=dates.fmt)


def pdf(doc: Document) -> bytes:
    from weasyprint import HTML

    return HTML(string=html(doc)).write_pdf()


def docx(doc: Document) -> bytes:
    """The same letter as an editable Word file (Word styles, Arial)."""
    from docx import Document as Word
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor

    from app.services.addresses import company_address
    from app.services.logo import find_logo

    word = Word()
    section = word.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    section.left_margin = section.right_margin = Cm(2.2)
    normal = word.styles["Normal"]
    normal.font.name, normal.font.size = "Arial", Pt(10.5)
    normal.paragraph_format.space_after = Pt(8)
    normal.paragraph_format.line_spacing = 1.2
    logo = find_logo()
    header = section.header.paragraphs[0]
    if logo is not None and logo.suffix.lower() in (".png", ".jpg", ".jpeg"):
        header.add_run().add_picture(str(logo), height=Cm(1.2))
    company = doc.company
    letterhead = word.add_paragraph()
    letterhead.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = letterhead.add_run(company.legal_name or "")
    run.bold, run.font.size = True, Pt(11)
    for line in [company_address(company)] + [x for x in (company.phone, company.email, company.website) if x]:
        for part in str(line).splitlines():
            letterhead.add_run("\n" + part).font.size = Pt(9)
    if company.company_number:
        letterhead.add_run(f"\nCompany number {company.company_number}").font.size = Pt(9)
    meta = word.add_paragraph()
    meta.add_run(f"Date: {dates.fmt(doc.date)}\nReference: {doc.reference}").font.color.rgb = RGBColor(0x47, 0x55, 0x69)
    word.add_paragraph("\n".join(doc.addressee))
    title = word.add_paragraph()
    title_run = title.add_run(doc.title)
    title_run.bold, title_run.font.size = True, Pt(12)
    for paragraph in doc.paragraphs:
        word.add_paragraph(paragraph)
    word.add_paragraph("Yours faithfully,")
    signature = word.add_paragraph("\n\n")
    signature.add_run(doc.signatory_name).bold = True
    signature.add_run(f"\n{doc.signatory_title}\n{company.legal_name}")
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run(f"{doc.reference} · {company.legal_name}").font.size = Pt(8)
    out = io.BytesIO()
    word.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- issuing


def next_reference(db: Session, on: date) -> str:
    prefix = f"HR-LTR-{on.year}-"
    taken = [r for r in db.scalars(select(Letter.reference).where(Letter.reference.like(prefix + "%")))]
    numbers = [int(r.rsplit("-", 1)[-1]) for r in taken if r.rsplit("-", 1)[-1].isdigit()]
    return f"{prefix}{(max(numbers) if numbers else 0) + 1:04d}"


def issue(db: Session, employee: Employee, key: str, include_salary: bool, addressee: str, purpose: str, user: User) -> Letter:
    """Make the PDF and Word letter, keep both (encrypted) and log it."""
    today = date.today()
    template = current(db, key) if key in TEMPLATES else None
    reference = next_reference(db, today)
    doc = compose(db, employee, key, include_salary, addressee, purpose, reference, template, today)
    pdf_name = files.store(pdf(doc), "pdf")
    docx_name = files.store(docx(doc), "docx")
    letter = Letter(reference=reference, employee_id=employee.id, template_key=key, template_version=template.version,
                    include_salary=bool(include_salary or key == "salary"), addressee=(addressee or "").strip() or None,
                    purpose=(purpose or "").strip() or None, pdf_name=pdf_name, docx_name=docx_name,
                    issued_by=user.name or user.email)
    db.add(letter)
    db.flush()
    audit.log(db, user, "letter_issue", employee, f"Issued {template.title} {reference}"
              + (" (with salary)" if letter.include_salary else ""))
    return letter


def sample_employee() -> Employee:
    """For Templates → Preview: an in-memory example, never saved."""
    return Employee(employee_number="EMP-0000", first_name="Alex", last_name="Sample", job_title="Warehouse Assistant",
                    department="Operations", start_date=date(2024, 3, 4), end_date=None, contract_type="full_time",
                    hours_per_week=Decimal("37.5"), pay_type="salary", annual_salary=Decimal("26000"), status="active",
                    country="GB", currency="GBP", engagement_type="employee")
