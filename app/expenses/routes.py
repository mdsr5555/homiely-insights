"""Reports → Expenses: Overview, Subscriptions & memberships, Purchases, Contractors, Loans, Credit
cards and Departments. Every tab has its own view and edit permissions (super admins only by
default); nothing is deleted, only archived. Each tab's routes are made in a loop (_register)."""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.auth import require
from app.db import get_db
from app.expenses import service
from app.expenses.models import (CURRENCIES, ExpenseContractorPayment, ExpenseDepartment, ExpenseLoanRepayment)
from app.expenses.service import KINDS, ExpenseError, Kind
from app.models import User
from app.services import dates, idempotency
from app.services.accounts import can
from app.services.sales import local_today
from app.templating import flash, templates

router = APIRouter(prefix="/expenses", dependencies=[Depends(require("expenses.view"))])
FILE_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}


def _tabs(user) -> list[tuple[str, str]]:
    tabs = [("overview", "Overview")]
    tabs += [(k.key, k.title) for k in KINDS.values() if can(user, f"{k.permission}.view")]
    if can(user, "expenses.departments.edit"):
        tabs.append(("departments", "Departments"))
    return tabs


def _page(request: Request, user, name: str, tab: str, status_code: int = 200, **extra):
    return templates.TemplateResponse(request, f"expenses/{name}.html", {
        "tab": tab, "tabs": _tabs(user), "money": service.money, "totals_text": service.totals_text,
        "field_text": service.show, "currencies": CURRENCIES, "today": local_today(), "fmt": dates.fmt, **extra},
        status_code=status_code)


@router.get("")
def expenses_home():
    return RedirectResponse("/expenses/overview", status_code=303)


@router.get("/overview")
def overview_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require("expenses.view"))):
    today = local_today()
    seen = {k: can(user, f"expenses.{k}.view") for k in KINDS}
    return _page(request, user, "overview", "overview", seen=seen,
                 data=service.overview(db, lambda k: seen[k], today))


# ---------------------------------------------------------------- departments


@router.get("/departments")
def departments_page(request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require("expenses.departments.edit"))):
    rows = db.query(ExpenseDepartment).order_by(ExpenseDepartment.position, ExpenseDepartment.name).all()
    return _page(request, user, "departments", "departments", rows=rows)


@router.post("/departments")
async def add_department(request: Request, db: Session = Depends(get_db),
                         user: User = Depends(require("expenses.departments.edit"))):
    form = await request.form()
    try:
        department = service.add_department(db, str(form.get("name") or ""), user)
    except ExpenseError as exc:
        db.rollback()
        flash(request, str(exc))
    else:
        flash(request, f"Added the department {department.name}.")
    return RedirectResponse("/expenses/departments", status_code=303)


@router.post("/departments/{department_id}")
async def change_department(department_id: int, request: Request, db: Session = Depends(get_db),
                            user: User = Depends(require("expenses.departments.edit"))):
    department = db.get(ExpenseDepartment, department_id)
    if department is None:
        raise HTTPException(status_code=404)
    form = await request.form()
    action = str(form.get("action") or "")
    try:
        if action == "rename":
            service.rename_department(db, department, str(form.get("name") or ""), user)
        elif action in ("on", "off"):
            service.set_department_active(db, department, action == "on", user)
    except ExpenseError as exc:
        db.rollback()
        flash(request, str(exc))
    return RedirectResponse("/expenses/departments", status_code=303)


# ---------------------------------------------------------------- each tab


async def _read_form(request: Request) -> tuple[dict, tuple[str, bytes] | None]:
    data = await request.form()
    form = {key: str(value) for key, value in data.items() if not isinstance(value, UploadFile)}
    upload = data.get("file")
    if isinstance(upload, UploadFile) and upload.filename:
        return form, (upload.filename, await upload.read(service.MAX_FILE_BYTES + 1))
    return form, None


def _register(kind: Kind) -> None:
    key, view, edit = kind.key, require(f"{kind.permission}.view"), require(f"{kind.permission}.edit")
    base = f"/{key}"

    def get_item(db: Session, item_id: int):
        item = db.get(kind.model, item_id)
        if item is None:
            raise HTTPException(status_code=404)
        return item

    def form_page(request, user, db, item, form, error=None, status_code=200):
        return _page(request, user, "form", key, status_code=status_code, kind=kind, item=item, form=form, error=error,
                     departments=service.departments(db, getattr(item, "department_id", None)),
                     cards=service.cards(db, getattr(item, "card_id", None)))

    def list_page(request: Request, show: str = "active", q: str = "", department: str = "", date_from: str = "",
                  date_to: str = "", db: Session = Depends(get_db), user: User = Depends(view)):
        error = None
        try:
            start = dates.parse(date_from, "from date")
            end = dates.parse(date_to, "to date")
        except dates.DateError as exc:
            start = end = None
            error = str(exc)
        dep = int(department) if department.isdigit() else None
        items = service.rows(db, kind, show == "archived", q[:100], dep, start, end)
        totals: dict = {}
        if key == "purchases":
            for item in items:
                totals[item.currency] = totals.get(item.currency, 0) + item.amount
        return _page(request, user, "list", key, kind=kind, items=items, show=show, q=q[:100], department=dep,
                     date_from=date_from, date_to=date_to, error=error, totals=totals,
                     departments=service.departments(db), can_edit=can(user, f"{kind.permission}.edit"))

    def new_page(request: Request, db: Session = Depends(get_db), user: User = Depends(edit)):
        return form_page(request, user, db, None, service.defaults(kind, local_today()))

    async def create(request: Request, db: Session = Depends(get_db), user: User = Depends(edit)):
        form, upload = await _read_form(request)
        token = form.get("form_token")
        if (again := idempotency.claim(db, token, user, f"expenses:{key}:new")) is not None:
            flash(request, idempotency.REPEAT_MESSAGE)
            return RedirectResponse(again, status_code=303)
        try:
            item = service.create(db, kind, form, user)
            if upload and key == "purchases":
                service.set_receipt(db, item, *upload, user)
        except ExpenseError as exc:
            db.rollback()
            return form_page(request, user, db, None, form, str(exc), 400)
        url = f"/expenses/{key}/{item.id}"
        idempotency.done(db, token, url)
        flash(request, f"Added the {kind.one} {kind.name(item)}.")
        return RedirectResponse(url, status_code=303)

    def item_page(item_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(view)):
        item = get_item(db, item_id)
        return _page(request, user, "item", key, kind=kind, item=item, history=service.history(db, key, item.id),
                     can_edit=can(user, f"{kind.permission}.edit"))

    def edit_page(item_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(edit)):
        item = get_item(db, item_id)
        return form_page(request, user, db, item, service.form_values(kind, item))

    async def save(item_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(edit)):
        item = get_item(db, item_id)
        form, upload = await _read_form(request)
        try:
            changed = service.update(db, kind, item, form, user)
            if upload and key == "purchases":
                service.set_receipt(db, item, *upload, user)
        except ExpenseError as exc:
            db.rollback()
            return form_page(request, user, db, get_item(db, item_id), form, str(exc), 400)
        flash(request, "Saved." if changed or upload else "Nothing changed.")
        return RedirectResponse(f"/expenses/{key}/{item.id}", status_code=303)

    async def archive(item_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(edit)):
        item = get_item(db, item_id)
        form = await request.form()
        archived = str(form.get("archived") or "1") == "1"
        service.set_archived(db, kind, item, archived, user)
        flash(request, f"{'Archived' if archived else 'Restored'} {kind.name(item)}.")
        return RedirectResponse(f"/expenses/{key}/{item.id}", status_code=303)

    router.add_api_route(base, list_page, methods=["GET"], name=f"expenses_{key}")
    router.add_api_route(f"{base}/new", new_page, methods=["GET"], name=f"expenses_{key}_new")
    router.add_api_route(f"{base}/new", create, methods=["POST"], name=f"expenses_{key}_create")
    router.add_api_route(f"{base}/{{item_id}}", item_page, methods=["GET"], name=f"expenses_{key}_item")
    router.add_api_route(f"{base}/{{item_id}}/edit", edit_page, methods=["GET"], name=f"expenses_{key}_edit")
    router.add_api_route(f"{base}/{{item_id}}/edit", save, methods=["POST"], name=f"expenses_{key}_save")
    router.add_api_route(f"{base}/{{item_id}}/archive", archive, methods=["POST"], name=f"expenses_{key}_archive")


# ---------------------------------------------------------------- receipts, payments, repayments


def _purchase(db: Session, item_id: int):
    item = db.get(KINDS["purchases"].model, item_id)
    if item is None:
        raise HTTPException(status_code=404)
    return item


@router.get("/purchases/{item_id}/receipt")
def purchase_receipt(item_id: int, db: Session = Depends(get_db), _user: User = Depends(require("expenses.purchases.view"))):
    purchase = _purchase(db, item_id)
    path = service.file_path("purchases", purchase.stored_name)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type=service.FILE_TYPES[path.suffix[1:]], filename=purchase.file_name,
                        content_disposition_type="inline", headers=FILE_HEADERS)


def _contractor(db: Session, item_id: int):
    item = db.get(KINDS["contractors"].model, item_id)
    if item is None:
        raise HTTPException(status_code=404)
    return item


@router.post("/contractors/{item_id}/payments")
async def add_payment(item_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require("expenses.contractors.edit"))):
    contractor = _contractor(db, item_id)
    form, upload = await _read_form(request)
    token = form.get("form_token")
    url = f"/expenses/contractors/{contractor.id}"
    if (again := idempotency.claim(db, token, user, f"expenses:payment:{contractor.id}")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    try:
        payment = service.add_payment(db, contractor, form, user, upload)
    except ExpenseError as exc:
        db.rollback()
        flash(request, str(exc))
        return RedirectResponse(url + "?" + urlencode({k: form.get(k, "") for k in ("date", "amount", "reference")}),
                                status_code=303)
    idempotency.done(db, token, url)
    flash(request, f"Added the payment of {service.money(payment.amount, payment.currency)}.")
    return RedirectResponse(url, status_code=303)


def _payment(db: Session, item_id: int, payment_id: int) -> ExpenseContractorPayment:
    payment = db.get(ExpenseContractorPayment, payment_id)
    if payment is None or payment.contractor_id != item_id:
        raise HTTPException(status_code=404)
    return payment


@router.get("/contractors/{item_id}/payments/{payment_id}/file")
def payment_file(item_id: int, payment_id: int, db: Session = Depends(get_db),
                 _user: User = Depends(require("expenses.contractors.view"))):
    payment = _payment(db, item_id, payment_id)
    path = service.file_path("contractors", payment.stored_name)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type=service.FILE_TYPES[path.suffix[1:]], filename=payment.file_name,
                        content_disposition_type="inline", headers=FILE_HEADERS)


@router.post("/contractors/{item_id}/payments/{payment_id}/remove")
def remove_payment(item_id: int, payment_id: int, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require("expenses.contractors.edit"))):
    payment = _payment(db, item_id, payment_id)
    service.remove_payment(db, payment, user)
    flash(request, "Removed the payment (it's in the history below).")
    return RedirectResponse(f"/expenses/contractors/{item_id}", status_code=303)


def _loan(db: Session, item_id: int):
    item = db.get(KINDS["loans"].model, item_id)
    if item is None:
        raise HTTPException(status_code=404)
    return item


@router.post("/loans/{item_id}/repayments")
async def add_repayment(item_id: int, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require("expenses.loans.edit"))):
    loan = _loan(db, item_id)
    form, _ = await _read_form(request)
    token = form.get("form_token")
    url = f"/expenses/loans/{loan.id}"
    if (again := idempotency.claim(db, token, user, f"expenses:repayment:{loan.id}")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    try:
        repayment = service.add_repayment(db, loan, form, user)
    except ExpenseError as exc:
        db.rollback()
        flash(request, str(exc))
        return RedirectResponse(url, status_code=303)
    idempotency.done(db, token, url)
    flash(request, f"Added the repayment of {service.money(repayment.amount, loan.currency)}.")
    return RedirectResponse(url, status_code=303)


@router.post("/loans/{item_id}/repayments/{repayment_id}/remove")
def remove_repayment(item_id: int, repayment_id: int, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require("expenses.loans.edit"))):
    repayment = db.get(ExpenseLoanRepayment, repayment_id)
    if repayment is None or repayment.loan_id != item_id:
        raise HTTPException(status_code=404)
    service.remove_repayment(db, repayment, user)
    flash(request, "Removed the repayment (it's in the history below).")
    return RedirectResponse(f"/expenses/loans/{item_id}", status_code=303)


for _kind in KINDS.values():
    _register(_kind)
