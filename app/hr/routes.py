"""HR Management pages (account menu → HR Management). Every page needs hr_view; each action its
own hr_* permission (services/accounts.py). Every view and change of an employee is logged."""
import calendar
import csv
import io
from datetime import date
from html import escape
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.db import get_db
from app.hr import audit, countries, crypto, employees as staff, files, letters, payroll
from app.hr.models import (CONTRACT_TYPES, DOCUMENT_TYPES, PAY_FREQUENCIES, PAY_TYPES, PENSION_OPTIONS, PENSION_RELIEF, RTW_CHECKS,
                           STUDENT_LOANS, AccessLog, CountrySetting, Employee, EmployeeDocument, Letter, PayRun,
                           Payslip)
from app.models import User
from app.services import dates
from app.templating import flash, templates

router = APIRouter(prefix="/hr", dependencies=[Depends(require("hr.view"))])


def page(request: Request, name: str, context: dict, status_code: int = 200):
    if not crypto.configured():
        return templates.TemplateResponse(request, "hr/not_configured.html", {}, status_code=503)
    context = {"money": countries.money, "country_name": countries.name, **context}  # money("PKR", 150000) -> PKR 150,000.00
    return templates.TemplateResponse(request, f"hr/{name}", context, status_code=status_code)


def _employee(db: Session, employee_id: int) -> Employee:
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    return employee


# ---------------------------------------------------------------- home and employees


@router.get("")
def home(request: Request, db: Session = Depends(get_db)):
    active = db.scalar(select(func.count()).select_from(Employee).where(Employee.status == "active")) if crypto.configured() else 0
    return page(request, "home.html", {
        "reminders": staff.reminders(db) if crypto.configured() else [], "active": active,
        "runs": db.scalars(select(PayRun).order_by(PayRun.period_start.desc()).limit(3)).all() if crypto.configured() else [],
    })


@router.get("/employees")
def employee_list(request: Request, q: str = "", status: str = "active", department: str = "",
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = select(Employee).order_by(Employee.last_name, Employee.first_name)
    if status in ("active", "leaver"):
        query = query.where(Employee.status == status)
    if department:
        query = query.where(Employee.department == department)
    if q.strip():
        like = q.strip()
        query = query.where(or_(Employee.first_name.icontains(like, autoescape=True), Employee.last_name.icontains(like, autoescape=True),
                                Employee.preferred_name.icontains(like, autoescape=True), Employee.employee_number.icontains(like, autoescape=True),
                                Employee.job_title.icontains(like, autoescape=True), Employee.email.icontains(like, autoescape=True)))
    rows = db.scalars(query).all() if crypto.configured() else []
    if crypto.configured():
        audit.log(db, user, "list", None, f"Viewed the employee list ({status}{', ' + department if department else ''}"
                  f"{', search ' + repr(q.strip()) if q.strip() else ''})")
    departments = sorted({d for d in db.scalars(select(Employee.department).distinct()) if d}) if crypto.configured() else []
    return page(request, "employees.html", {"rows": rows, "q": q, "status": status, "department": department,
                                            "departments": departments})


def _form_context(db: Session, employee: Employee | None, values: dict, error: str | None = None) -> dict:
    others = db.scalars(select(Employee).where(Employee.status == "active").order_by(Employee.last_name)).all()
    return {"employee": employee, "v": values, "error": error, "fields": staff.FIELDS, "field_sections": staff.SECTIONS,
            "sensitive": staff.SENSITIVE, "masked": staff.masked(employee) if employee else {},
            "uk_only": staff.UK_ONLY, "outside_uk_only": staff.OUTSIDE_UK_ONLY, "pension_only": staff.PENSION_ONLY,
            "country_currency": {code: c.currency for code, c in countries.COUNTRIES.items()},
            "managers": [o for o in others if not employee or o.id != employee.id],
            "users": db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.name)).all(),
            # HR Management → Departments; a department typed before the list (or switched off since) stays offered.
            "departments": _department_choices(db, values.get("department"))}


def _department_choices(db: Session, current: str | None) -> list[str]:
    from app.hr.directory import active_department_names

    names = active_department_names(db)
    return names + [current] if current and current not in names else names


def _values(employee: Employee) -> dict:
    values = {}
    for name in staff.FIELDS:
        if name in staff.SENSITIVE:
            continue  # never put into the form: blank means "unchanged"
        value = getattr(employee, name)
        values[name] = dates.fmt(value) if isinstance(value, date) else ("" if value is None else str(value))
    return values


@router.get("/employees/new")
def new_employee(request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.manage"))):
    return page(request, "employee_form.html", _form_context(db, None, {"pay_type": "salary", "pay_frequency": "monthly",
                                                                          "student_loan": "none", "contract_type": "full_time",
                                                                          "pension_relief": "relief_at_source", "pension": "none", "country": "GB",
                                                                          "currency": "GBP", "engagement_type": "employee",
                                                                          "payment_method": "bank_transfer"}))


@router.post("/employees/new")
async def create_employee(request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.manage"))):
    values = {k: str(v) for k, v in (await request.form()).items()}
    try:
        employee = staff.save(db, values, user)
        db.commit()
    except staff.EmployeeError as exc:
        db.rollback()
        return page(request, "employee_form.html", _form_context(db, None, values, str(exc)), 400)
    flash(request, f"Added {employee.display_name} ({employee.employee_number}).")
    return RedirectResponse(f"/hr/employees/{employee.id}", status_code=303)


@router.get("/employees/{employee_id}")
def employee_page(employee_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not crypto.configured():
        return page(request, "employee.html", {})
    employee = _employee(db, employee_id)
    audit.log(db, user, "view", employee, "Viewed the employee record")
    payslips = db.scalars(select(Payslip).join(PayRun).where(Payslip.employee_id == employee.id)
                          .order_by(PayRun.payment_date.desc(), Payslip.id.desc())).all()
    allowed_from = staff.deletable_from(db, employee)
    return page(request, "employee.html", {
        "e": employee, "masked": staff.masked(employee), "sensitive": staff.SENSITIVE, "fields": staff.FIELDS,
        "field_sections": staff.sections_for(employee.country, employee.pension), "payslips": payslips, "deletable_from": allowed_from,
        "can_delete_now": employee.status == "leaver" and (allowed_from is None or date.today() >= allowed_from),
        "letters": db.scalars(select(Letter).where(Letter.employee_id == employee.id).order_by(Letter.issued_at.desc())).all(),
        "log": db.scalars(select(AccessLog).where(AccessLog.employee_id == employee.id).order_by(AccessLog.id.desc()).limit(100)).all(),
        "document_types": DOCUMENT_TYPES, "templates": letters.TEMPLATES, "labels": {
            "contract_type": CONTRACT_TYPES, "pay_type": PAY_TYPES, "pay_frequency": PAY_FREQUENCIES,
            "student_loan": STUDENT_LOANS, "pension_relief": PENSION_RELIEF, "rtw_check_type": RTW_CHECKS,
            "pension": PENSION_OPTIONS,
            "country": countries.COUNTRY_CHOICES, "engagement_type": countries.ENGAGEMENT_TYPES,
            "payment_method": countries.PAYMENT_METHODS},
    })


@router.get("/employees/{employee_id}/edit")
def edit_employee(employee_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.manage"))):
    employee = _employee(db, employee_id)
    audit.log(db, user, "view", employee, "Opened the edit form")
    return page(request, "employee_form.html", _form_context(db, employee, _values(employee)))


@router.post("/employees/{employee_id}/edit")
async def update_employee(employee_id: int, request: Request, db: Session = Depends(get_db),
                          user: User = Depends(require("hr.manage"))):
    employee = _employee(db, employee_id)
    values = {k: str(v) for k, v in (await request.form()).items()}
    try:
        staff.save(db, values, user, employee)
        db.commit()
    except staff.EmployeeError as exc:
        db.rollback()
        return page(request, "employee_form.html", _form_context(db, _employee(db, employee_id), values, str(exc)), 400)
    flash(request, "Saved.")
    return RedirectResponse(f"/hr/employees/{employee_id}", status_code=303)


@router.post("/employees/{employee_id}/reveal/{field}")
def reveal(employee_id: int, field: str, db: Session = Depends(get_db), user: User = Depends(require("hr.reveal_sensitive"))):
    if field not in staff.SENSITIVE:
        raise HTTPException(status_code=404)
    employee = _employee(db, employee_id)
    audit.log(db, user, "reveal", employee, f"Revealed the {staff.SENSITIVE[field].lower()}")
    db.commit()
    return JSONResponse({"value": staff.revealed(employee, field)}, headers={"Cache-Control": "no-store"})


@router.post("/employees/{employee_id}/archive")
def archive_employee(employee_id: int, request: Request, end_date: str = Form(""), reason: str = Form(""),
                     db: Session = Depends(get_db), user: User = Depends(require("hr.manage"))):
    employee = _employee(db, employee_id)
    try:
        staff.archive(db, employee, user, dates.parse(end_date, "end date"), reason)
        db.commit()
    except (staff.EmployeeError, dates.DateError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"{employee.display_name} is archived as a leaver.")
    return RedirectResponse(f"/hr/employees/{employee_id}", status_code=303)


@router.post("/employees/{employee_id}/restore")
def restore_employee(employee_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.manage"))):
    employee = _employee(db, employee_id)
    staff.restore(db, employee, user)
    db.commit()
    flash(request, f"{employee.display_name} is active again.")
    return RedirectResponse(f"/hr/employees/{employee_id}", status_code=303)


@router.post("/employees/{employee_id}/delete")
def delete_employee(employee_id: int, request: Request, typed_name: str = Form(""), db: Session = Depends(get_db),
                    user: User = Depends(require("hr.delete"))):
    employee = _employee(db, employee_id)
    try:
        staff.hard_delete(db, employee, typed_name, user)
        db.commit()
    except staff.EmployeeError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/hr/employees/{employee_id}#delete", status_code=303)
    flash(request, "The employee and their records were deleted permanently.")
    return RedirectResponse("/hr/employees?status=leaver", status_code=303)


# ---------------------------------------------------------------- documents


@router.post("/employees/{employee_id}/documents")
def upload_document(employee_id: int, request: Request, document: UploadFile = File(...), kind: str = Form("other"),
                    title: str = Form(""), document_date: str = Form(""), db: Session = Depends(get_db),
                    user: User = Depends(require("hr.manage"))):
    employee = _employee(db, employee_id)
    try:
        if kind not in DOCUMENT_TYPES:
            raise files.FileError("Choose a document type.")
        data = document.file.read(files.MAX_BYTES + 1)
        ext, content_type = files.check_upload(document.filename or "", data)
        day = dates.parse(document_date, "document date")
        stored = files.store(data, ext)
        record = EmployeeDocument(employee_id=employee.id, kind=kind, title=(title.strip() or document.filename or "Document")[:200],
                                  document_date=day, filename=(document.filename or f"document.{ext}")[:255], stored_name=stored,
                                  content_type=content_type, size=len(data), uploaded_by=user.name or user.email)
        db.add(record)
        audit.log(db, user, "document_upload", employee, f"Uploaded {DOCUMENT_TYPES[kind]}: {record.title}")
        db.commit()
    except (files.FileError, dates.DateError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, "Document uploaded (stored encrypted).")
    return RedirectResponse(f"/hr/employees/{employee_id}#documents", status_code=303)


@router.get("/employees/{employee_id}/documents/{document_id}")
def download_document(employee_id: int, document_id: int, db: Session = Depends(get_db), user: User = Depends(require("hr.documents"))):
    record = db.get(EmployeeDocument, document_id)
    if record is None or record.employee_id != employee_id:
        raise HTTPException(status_code=404)
    audit.log(db, user, "document_view", record.employee, f"Opened {record.title}")
    db.commit()
    return Response(files.read(record.stored_name), media_type=record.content_type, headers={
        "Content-Disposition": "inline; filename*=UTF-8''" + quote(record.filename), "Cache-Control": "no-store"})


@router.post("/employees/{employee_id}/documents/{document_id}/delete")
def delete_document(employee_id: int, document_id: int, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require("hr.manage"))):
    record = db.get(EmployeeDocument, document_id)
    if record is None or record.employee_id != employee_id:
        raise HTTPException(status_code=404)
    audit.log(db, user, "document_delete", record.employee, f"Deleted {record.title}")
    files.remove(record.stored_name)
    db.delete(record)
    db.commit()
    flash(request, "Document deleted.")
    return RedirectResponse(f"/hr/employees/{employee_id}#documents", status_code=303)


# ---------------------------------------------------------------- payroll


@router.get("/payroll")
def payroll_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.view"))):
    today = date.today()
    in_use = sorted({c or countries.UK for c in db.scalars(select(Employee.country).distinct())} | {countries.UK},
                    key=lambda c: (c != countries.UK, countries.name(c)))
    return page(request, "payroll.html", {"runs": db.scalars(select(PayRun).order_by(PayRun.period_start.desc())).all(),
                                          "month": today.strftime("%Y-%m"), "today": today, "frequencies": PAY_FREQUENCIES,
                                          "tax_years": [(c, countries.name(c), countries.tax_year_start(db, c),
                                                         countries.COUNTRIES[c].tax_year_start if c in countries.COUNTRIES else (1, 1))
                                                        for c in in_use],
                                          "month_names": list(calendar.month_name)[1:]})


@router.post("/payroll/tax-years")
async def save_tax_years(request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    """When each country's tax year starts (for year-to-date figures and the retention period)."""
    form = await request.form()
    changed = []
    for country in countries.COUNTRIES:
        month, day = str(form.get(f"month_{country}", "")), str(form.get(f"day_{country}", ""))
        if not (month and day):
            continue
        try:
            start = date(2025, int(month), int(day))  # not a leap year: no 29 February
        except ValueError:
            flash(request, f"{countries.name(country)}: choose a real date for the tax year start.", "error")
            return RedirectResponse("/hr/payroll#tax-years", status_code=303)
        row = db.get(CountrySetting, country)
        if (start.month, start.day) == countries.COUNTRIES[country].tax_year_start:
            if row is not None:
                db.delete(row)
                changed.append(f"{countries.name(country)} back to {start:%d %B}")
            continue
        if row is None:
            row = CountrySetting(country=country)
            db.add(row)
        if (row.tax_year_start_month, row.tax_year_start_day) != (start.month, start.day):
            row.tax_year_start_month, row.tax_year_start_day, row.updated_by = start.month, start.day, user.name or user.email
            changed.append(f"{countries.name(country)} from {start:%d %B}")
    if changed:
        audit.log(db, user, "payroll_tax_years", None, "Tax year starts: " + "; ".join(changed))
    db.commit()
    flash(request, "Tax years saved." if changed else "No changes.")
    return RedirectResponse("/hr/payroll#tax-years", status_code=303)


@router.post("/payroll")
def create_run(request: Request, frequency: str = Form("monthly"), month: str = Form(""), week_start: str = Form(""),
               payment_date: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    try:
        if frequency == "monthly":
            try:
                year, number = (int(x) for x in month.split("-"))
                start = date(year, number, 1)
            except ValueError:
                raise payroll.PayrollError("Choose the month.") from None
        else:
            start = dates.parse(week_start, "week start date", required=True)
        paid = dates.parse(payment_date, "payment date", required=True)
        run = payroll.create_run(db, frequency, start, paid, user)
        db.commit()
    except (payroll.PayrollError, dates.DateError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse("/hr/payroll", status_code=303)
    flash(request, f"Pay run {run.label} created with {len(run.payslips)} payslips, pre-filled from last time. Check each one.")
    return RedirectResponse(f"/hr/payroll/{run.id}", status_code=303)


def _run(db: Session, run_id: int) -> PayRun:
    run = db.get(PayRun, run_id)
    if run is None:
        raise HTTPException(status_code=404)
    return run


@router.get("/payroll/{run_id}")
def run_page(run_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.view"))):
    run = _run(db, run_id)
    audit.log(db, user, "payroll_view", None, f"Viewed pay run {run.label}")
    return page(request, "pay_run.html", {"run": run, "s": payroll.summary(run), "columns": payroll.amount_columns(run),
                                          "problems": {p.id: payroll.problems(p) for p in run.payslips}})


@router.post("/payroll/{run_id}/rates")
async def save_rates(run_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    """This run's exchange rates, for the summary's GBP equivalent (1 GBP = x of each currency)."""
    run = _run(db, run_id)
    form = await request.form()
    try:
        payroll.set_rates(db, run, {k[5:]: str(v) for k, v in form.items() if k.startswith("rate_")}, user)
        db.commit()
    except payroll.PayrollError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, "Exchange rates saved.")
    return RedirectResponse(f"/hr/payroll/{run_id}#gbp", status_code=303)


@router.post("/payroll/{run_id}/approve")
def approve_run(run_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.approve"))):
    run = _run(db, run_id)
    try:
        payroll.approve_run(db, run, user)
        db.commit()
    except payroll.PayrollError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"{run.label} approved: its payslips are locked.")
    return RedirectResponse(f"/hr/payroll/{run_id}", status_code=303)


@router.get("/payroll/{run_id}/export.{kind}")
def export_run(run_id: int, kind: str, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    if kind not in ("csv", "xlsx"):
        raise HTTPException(status_code=404)
    run = _run(db, run_id)
    s = payroll.summary(run)
    columns = payroll.TEXT_COLUMNS + payroll.amount_columns(run)
    header = [label for _, label in columns]
    text_keys = [key for key, _ in payroll.TEXT_COLUMNS]
    body = [[r[key] if key in text_keys else float(r[key]) for key, _ in columns] for r in s.rows]
    blanks = [""] * (len(text_keys) - 2)
    amounts_columns = payroll.amount_columns(run)
    footer = [["Total", *blanks, code] + [float(amounts[key]) for key, _ in amounts_columns]
              for code, amounts in s.totals.items()]
    if s.gbp is not None and set(s.totals) != {"GBP"}:
        footer.append(["Total in GBP (at this run's exchange rates)", *blanks, "GBP"]
                      + [float(s.gbp[key]) if key in s.gbp else "" for key, _ in amounts_columns])
    audit.log(db, user, "payroll_export", None, f"Exported pay run {run.label} ({kind})")
    db.commit()
    stem = f"Payroll {run.label}".replace("/", "-")
    if kind == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([f"Payroll summary: {run.label}, paid {dates.fmt(run.payment_date)}, status {run.status}"])
        writer.writerows([header, *body, *footer])
        return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Payroll summary"
    sheet.append([f"Payroll summary: {run.label}, paid {dates.fmt(run.payment_date)}"])
    sheet.append(header)
    for row in body:
        sheet.append(row)
    for row in footer:
        sheet.append(row)
    for cell in [*sheet[2], *(c for r in sheet.iter_rows(min_row=sheet.max_row - len(footer) + 1) for c in r)]:
        cell.font = Font(bold=True)
    out = io.BytesIO()
    book.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})


def _payslip(db: Session, payslip_id: int) -> Payslip:
    payslip = db.get(Payslip, payslip_id)
    if payslip is None:
        raise HTTPException(status_code=404)
    return payslip


@router.get("/payslips/{payslip_id}")
def payslip_page(payslip_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.view"))):
    payslip = _payslip(db, payslip_id)
    audit.log(db, user, "payslip_view", payslip.employee, f"Viewed the {payslip.pay_run.label} payslip")
    start = payroll.tax_year_start(db, payslip)
    return page(request, "payslip.html", {"p": payslip, "t": payroll.totals(payslip), "ytd": payroll.year_to_date(db, payslip),
                                          "problems": payroll.problems(payslip), "line_sections": payroll.sections_for(payslip.employee),
                                          "tax_year": payroll.tax_year_label(payslip.pay_run.payment_date, start),
                                          "tax_year_from": f"{start[1]} {date(2025, start[0], 1):%B}",
                                          "adjustments": db.scalars(select(Payslip).where(Payslip.adjusts_id == payslip.id)).all()})


@router.post("/payslips/{payslip_id}")
async def save_payslip(payslip_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    payslip = _payslip(db, payslip_id)
    form = await request.form()
    try:
        payroll.save_lines(db, payslip, {k: form.getlist(k) for k in form.keys()}, user)
        db.commit()
    except payroll.PayrollError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        issues = payroll.problems(payslip)
        flash(request, "Saved." + (f" Still to fix before approval: {', '.join(issues)}." if issues else ""))
    return RedirectResponse(f"/hr/payslips/{payslip_id}", status_code=303)


@router.post("/payslips/{payslip_id}/remove")
def remove_payslip(payslip_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    payslip = _payslip(db, payslip_id)
    run_id = payslip.pay_run_id
    try:
        payroll.remove_payslip(db, payslip, user)
        db.commit()
    except payroll.PayrollError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(f"/hr/payroll/{run_id}", status_code=303)


@router.post("/payslips/{payslip_id}/adjust")
def adjust_payslip(payslip_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    try:
        adjustment = payroll.adjust(db, _payslip(db, payslip_id), user)
        db.commit()
    except payroll.PayrollError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/hr/payslips/{payslip_id}", status_code=303)
    flash(request, "Adjustment payslip started: add the correcting lines (negative amounts allowed), then approve it.")
    return RedirectResponse(f"/hr/payslips/{adjustment.id}", status_code=303)


@router.post("/payslips/{payslip_id}/approve")
def approve_adjustment(payslip_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("payroll.approve"))):
    payslip = _payslip(db, payslip_id)
    try:
        payroll.approve_adjustment(db, payslip, user)
        db.commit()
    except payroll.PayrollError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, "Adjustment approved and locked.")
    return RedirectResponse(f"/hr/payslips/{payslip_id}", status_code=303)


@router.get("/payslips/{payslip_id}/pdf")
def payslip_pdf(payslip_id: int, db: Session = Depends(get_db), user: User = Depends(require("payroll.manage"))):
    payslip = _payslip(db, payslip_id)
    audit.log(db, user, "payslip_download", payslip.employee, f"Downloaded the {payslip.pay_run.label} payslip PDF")
    db.commit()
    return Response(payroll.pdf(db, payslip), media_type="application/pdf", headers={
        "Content-Disposition": "inline; filename*=UTF-8''" + quote(payroll.file_name(payslip)), "Cache-Control": "no-store"})


@router.post("/payslips/{payslip_id}/email")
def email_payslip(payslip_id: int, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require("payroll.manage"))):
    from app.services.email import EmailError

    payslip = _payslip(db, payslip_id)
    try:
        address = payroll.email(db, payslip, user)
        db.commit()
    except (payroll.PayrollError, EmailError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"Payslip emailed to {address}.")
    return RedirectResponse(request.headers.get("referer") or f"/hr/payslips/{payslip_id}", status_code=303)


# ---------------------------------------------------------------- letters


@router.get("/employees/{employee_id}/letters/new")
def new_letter(employee_id: int, request: Request, template: str = "employment", db: Session = Depends(get_db),
               user: User = Depends(require("hr.letters"))):
    employee = _employee(db, employee_id)
    return page(request, "letter_new.html", {"e": employee, "templates": letters.TEMPLATES,
                                             "chosen": template if template in letters.TEMPLATES else "employment"})


def _letter_form(form) -> tuple[str, bool, str, str]:
    return (str(form.get("template", "")), form.get("include_salary") == "yes", str(form.get("addressee", "")),
            str(form.get("purpose", "")))


@router.post("/employees/{employee_id}/letters/preview")
async def preview_letter(employee_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.letters"))):
    employee = _employee(db, employee_id)
    key, salary, addressee, purpose = _letter_form(await request.form())
    try:
        doc = letters.compose(db, employee, key, salary, addressee, purpose, "PREVIEW (not issued)")
    except letters.LetterError as exc:
        return HTMLResponse(f"<p>{escape(str(exc))}</p>", status_code=400)
    audit.log(db, user, "letter_preview", employee, f"Previewed a {letters.TEMPLATES[key][0].lower()}")
    db.commit()
    return HTMLResponse(letters.html(doc), headers={"Cache-Control": "no-store"})


@router.post("/employees/{employee_id}/letters")
async def issue_letter(employee_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.letters"))):
    employee = _employee(db, employee_id)
    key, salary, addressee, purpose = _letter_form(await request.form())
    try:
        letter = letters.issue(db, employee, key, salary, addressee, purpose, user)
        db.commit()
    except letters.LetterError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/hr/employees/{employee_id}/letters/new?template={quote(key)}", status_code=303)
    flash(request, f"Letter {letter.reference} issued: download the PDF or Word file below.")
    return RedirectResponse(f"/hr/employees/{employee_id}#letters", status_code=303)


@router.get("/letters/{letter_id}/{kind}")
def download_letter(letter_id: int, kind: str, db: Session = Depends(get_db), user: User = Depends(require("hr.documents"))):
    letter = db.get(Letter, letter_id)
    if letter is None or kind not in ("pdf", "docx"):
        raise HTTPException(status_code=404)
    audit.log(db, user, "letter_download", letter.employee, f"Downloaded letter {letter.reference} ({kind})")
    db.commit()
    data = files.read(letter.pdf_name if kind == "pdf" else letter.docx_name)
    name = f"{letters.TEMPLATES.get(letter.template_key, ('Letter',))[0]} {letter.reference}.{kind}"
    return Response(data, media_type=files.GENERATED[kind], headers={
        "Content-Disposition": f"{'inline' if kind == 'pdf' else 'attachment'}; filename*=UTF-8''" + quote(name),
        "Cache-Control": "no-store"})


# ---------------------------------------------------------------- access log


@router.get("/access-log")
def access_log(request: Request, page_number: int = 1, db: Session = Depends(get_db), user: User = Depends(current_user)):
    from sqlalchemy import func
    from app.services.paging import page_size, paginate
    raw = request.query_params.get("page", "")
    number = int(raw) if raw.isdigit() else page_number  # (older links say page_number)
    pager = paginate(db.scalar(select(func.count()).select_from(AccessLog)) or 0, number, page_size(request, db), "/hr/access-log")
    rows = db.scalars(select(AccessLog).order_by(AccessLog.id.desc()).offset(pager.offset).limit(pager.per_page)).all()
    employees = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_({r.employee_id for r in rows if r.employee_id})))}
    return page(request, "access_log.html", {"rows": rows, "employees": employees, "pager": pager})
