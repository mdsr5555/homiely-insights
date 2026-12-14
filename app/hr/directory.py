"""HR Management → Departments and Accountants: lists the rest of the app uses (Expenses, the
employee form's Department; Expenses → Export emails accountants). Not confidential (public
schema); each change is in HR's Access log."""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.hr import audit
from app.models import User
from app.org_models import Accountant, Department
from app.templating import flash, templates

router = APIRouter(prefix="/hr", dependencies=[Depends(require("hr.view"))])
ACCOUNTANT_FIELDS = {"name": ("Name", 200, True), "firm": ("Firm", 200, False), "email": ("Email", 320, False),
                     "phone": ("Phone", 50, False), "notes": ("Notes", 2000, False)}


class DirectoryError(ValueError):
    pass


# ---------------------------------------------------------------- departments


def all_departments(db: Session) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.position, Department.name)))


def active_department_names(db: Session) -> list[str]:
    return [d.name for d in all_departments(db) if d.active]


def _name(value: str) -> str:
    name = " ".join(value.split())[:100]
    if not name:
        raise DirectoryError("Please type the department's name.")
    return name


def _clash(db: Session, name: str, other: int | None = None) -> None:
    query = select(Department).where(Department.name.ilike(name))
    if other:
        query = query.where(Department.id != other)
    if db.scalar(query):
        raise DirectoryError(f"There's already a department called {name}.")


def add_department(db: Session, name: str, user) -> Department:
    name = _name(name)
    _clash(db, name)
    last = db.scalar(select(Department.position).order_by(Department.position.desc()).limit(1)) or 0
    department = Department(name=name, active=True, position=last + 1)
    db.add(department)
    audit.log(db, user, "department_add", None, f"Added the department {name}")
    return department


def rename_department(db: Session, department: Department, name: str, user) -> None:
    name = _name(name)
    _clash(db, name, department.id)
    if name != department.name:
        audit.log(db, user, "department_rename", None, f"Renamed the department {department.name} to {name}")
        department.name = name


def set_department_active(db: Session, department: Department, active: bool, user) -> None:
    if department.active != active:
        department.active = active
        audit.log(db, user, "department_on" if active else "department_off", None,
                  f"Switched {'on' if active else 'off'} the department {department.name}")


@router.get("/departments")
def departments_page(request: Request, db: Session = Depends(get_db), _user: User = Depends(require("hr.departments.edit"))):
    return templates.TemplateResponse(request, "hr/departments.html", {"rows": all_departments(db)})


@router.post("/departments")
async def departments_add(request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.departments.edit"))):
    form = await request.form()
    try:
        department = add_department(db, str(form.get("name") or ""), user)
    except DirectoryError as exc:
        db.rollback()
        flash(request, str(exc))
    else:
        flash(request, f"Added the department {department.name}.")
    return RedirectResponse("/hr/departments", status_code=303)


@router.post("/departments/{department_id}")
async def departments_change(department_id: int, request: Request, db: Session = Depends(get_db),
                             user: User = Depends(require("hr.departments.edit"))):
    department = db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=404)
    form = await request.form()
    action = str(form.get("action") or "")
    try:
        if action == "rename":
            rename_department(db, department, str(form.get("name") or ""), user)
        elif action in ("on", "off"):
            set_department_active(db, department, action == "on", user)
    except DirectoryError as exc:
        db.rollback()
        flash(request, str(exc))
    return RedirectResponse("/hr/departments", status_code=303)


# ---------------------------------------------------------------- accountants


def parse_accountant(form) -> dict:
    values = {}
    for name, (label, maxlength, required) in ACCOUNTANT_FIELDS.items():
        value = " ".join(str(form.get(name) or "").split()) if name != "notes" else str(form.get(name) or "").strip()
        if required and not value:
            raise DirectoryError(f"Please fill in the {label.lower()}.")
        if len(value) > maxlength:
            raise DirectoryError(f"{label} is too long (at most {maxlength} characters).")
        values[name] = value or None
    if values["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"]):
        raise DirectoryError("The email doesn't look like an email address.")
    return values


def _accountant(db: Session, accountant_id: int) -> Accountant:
    accountant = db.get(Accountant, accountant_id)
    if accountant is None:
        raise HTTPException(status_code=404)
    return accountant


def _accountants_page(request, db, show="active", form=None, editing=None, error=None, status_code=200):
    rows = list(db.scalars(select(Accountant).where(Accountant.archived.is_(show == "archived")).order_by(Accountant.name)))
    return templates.TemplateResponse(request, "hr/accountants.html", {
        "rows": rows, "show": show, "form": form or {}, "editing": editing, "error": error,
        "fields": ACCOUNTANT_FIELDS}, status_code=status_code)


@router.get("/accountants")
def accountants_page(request: Request, show: str = "active", edit: int | None = None, db: Session = Depends(get_db),
                     _user: User = Depends(require("hr.accountants.view"))):
    editing = db.get(Accountant, edit) if edit else None
    form = {name: getattr(editing, name) or "" for name in ACCOUNTANT_FIELDS} if editing else {}
    return _accountants_page(request, db, show, form, editing)


@router.post("/accountants")
async def accountants_add(request: Request, db: Session = Depends(get_db), user: User = Depends(require("hr.accountants.edit"))):
    form = await request.form()
    try:
        accountant = Accountant(**parse_accountant(form))
    except DirectoryError as exc:
        return _accountants_page(request, db, form=dict(form), error=str(exc), status_code=400)
    db.add(accountant)
    audit.log(db, user, "accountant_add", None, f"Added the accountant {accountant.label}")
    flash(request, f"Added {accountant.name}.")
    return RedirectResponse("/hr/accountants", status_code=303)


@router.post("/accountants/{accountant_id}")
async def accountants_save(accountant_id: int, request: Request, db: Session = Depends(get_db),
                           user: User = Depends(require("hr.accountants.edit"))):
    accountant = _accountant(db, accountant_id)
    form = await request.form()
    try:
        values = parse_accountant(form)
    except DirectoryError as exc:
        return _accountants_page(request, db, form=dict(form), editing=accountant, error=str(exc), status_code=400)
    changed = [ACCOUNTANT_FIELDS[k][0] for k, v in values.items() if getattr(accountant, k) != v]
    for key, value in values.items():
        setattr(accountant, key, value)
    if changed:
        audit.log(db, user, "accountant_edit", None, f"Changed the accountant {accountant.label}: {', '.join(changed)}")
    flash(request, "Saved." if changed else "Nothing changed.")
    return RedirectResponse("/hr/accountants", status_code=303)


@router.post("/accountants/{accountant_id}/archive")
async def accountants_archive(accountant_id: int, request: Request, db: Session = Depends(get_db),
                              user: User = Depends(require("hr.accountants.edit"))):
    accountant = _accountant(db, accountant_id)
    archived = str((await request.form()).get("archived") or "1") == "1"
    if accountant.archived != archived:
        accountant.archived = archived
        audit.log(db, user, "accountant_archive" if archived else "accountant_restore", None,
                  f"{'Archived' if archived else 'Restored'} the accountant {accountant.label}")
    flash(request, f"{'Archived' if archived else 'Restored'} {accountant.name}.")
    return RedirectResponse("/hr/accountants" + ("?show=archived" if not archived else ""), status_code=303)
