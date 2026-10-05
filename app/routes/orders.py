"""Orders tab: purchase orders to goods suppliers (PLAN.md sections 6 and 9).

Everyone can view orders. Super admins and admins create, edit, change status, delete
drafts and manage attachments; the server refuses everyone else.
"""
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, require
from app.db import get_db
from app.models import (
    CURRENCIES,
    CURRENCY_SYMBOLS,
    MANUAL_ORDER_STATUSES,
    ORDER_STATUSES,
    PRODUCTION_STATUSES,
    PurchaseOrder,
    PurchaseOrderAttachment,
    PurchaseOrderLine,
    Sku,
    Supplier,
    User,
)
from app.services.orders import (
    LineForm,
    OrderError,
    _decimal,
    apply_lines,
    attachment_path,
    check_attachment,
    check_deposit,
    check_payment_dates,
    default_ready_date,
    delete_attachment_file,
    next_po_number,
    parse_lines,
    plain_number,
    save_attachment,
    set_status,
)
from app.services.sales import local_today
from app.services.shipments import (
    SHIPPABLE_ORDER_STATUSES,
    arrival_note,
    shipped_by_sku,
    update_order_status,
)
from app.services.skus import listed_skus
from app.templating import flash, templates

router = APIRouter(prefix="/orders", dependencies=[Depends(current_user)])

HEADER_FIELDS = (
    "supplier_id", "order_date", "currency", "status", "deposit_type", "deposit_value",
    "deposit_paid_date", "balance_paid_date", "expected_ready_date", "notes", "packaging_notes",
)
LINE_FIELDS = ("sku", "units", "price", "per_carton", "length", "width", "height", "weight", "uk", "fr", "private")


class OrderForm:
    """Everything the order form posts. Lines come as one list per field."""

    def __init__(
        self,
        supplier_id: str = Form(""),
        order_date: str = Form(""),
        currency: str = Form(""),
        status: str = Form("draft"),
        deposit_type: str = Form("percent"),
        deposit_value: str = Form(""),
        deposit_paid_date: str = Form(""),
        balance_paid_date: str = Form(""),
        expected_ready_date: str = Form(""),
        notes: str = Form(""),
        packaging_notes: str = Form(""),
        line_sku: list[str] = Form([]),
        line_units: list[str] = Form([]),
        line_price: list[str] = Form([]),
        line_per_carton: list[str] = Form([]),
        line_length: list[str] = Form([]),
        line_width: list[str] = Form([]),
        line_height: list[str] = Form([]),
        line_weight: list[str] = Form([]),
        line_uk: list[str] = Form([]),
        line_fr: list[str] = Form([]),
        line_private: list[str] = Form([]),
        attachments: list[UploadFile] = File([]),
    ):
        self.header = {
            "supplier_id": supplier_id, "order_date": order_date, "currency": currency, "status": status,
            "deposit_type": deposit_type, "deposit_value": deposit_value,
            "deposit_paid_date": deposit_paid_date, "balance_paid_date": balance_paid_date,
            "expected_ready_date": expected_ready_date, "notes": notes, "packaging_notes": packaging_notes,
        }
        self.lines = LineForm(
            sku=line_sku, units=line_units, price=line_price, per_carton=line_per_carton,
            length=line_length, width=line_width, height=line_height, weight=line_weight,
            uk=line_uk, fr=line_fr, private=line_private,
        )
        # Browsers send an empty file part when nothing was chosen.
        self.files = [f for f in attachments if f.filename]

    def line_rows(self) -> list[dict[str, str]]:
        """The posted lines, to show the form again after a mistake."""
        lists = [getattr(self.lines, name) for name in LINE_FIELDS]
        count = max((len(values) for values in lists), default=0)
        return [
            {name: (values[i] if i < len(values) else "") for name, values in zip(LINE_FIELDS, lists)}
            for i in range(count)
        ]


# ---------------------------------------------------------------- helpers


def _orderable_skus(db: Session, include_ids: set[int] = frozenset()) -> list[Sku]:
    """Active, non-archived listed SKUs, plus any already on the order (so editing still works)."""
    skus = {s.id: s for s in listed_skus(db) if s.listing_status == "active"}
    missing = include_ids - skus.keys()
    if missing:
        skus.update({s.id: s for s in db.scalars(select(Sku).where(Sku.id.in_(missing)))})
    return sorted(skus.values(), key=lambda s: s.seller_sku)


def _goods_suppliers(db: Session, include_id: int | None = None) -> list[Supplier]:
    stmt = select(Supplier).where(
        Supplier.type == "goods", or_(Supplier.active.is_(True), Supplier.id == (include_id or -1))
    )
    return list(db.scalars(stmt.order_by(Supplier.name)))


def _get_order(db: Session, order_id: int) -> PurchaseOrder:
    order = db.scalar(
        select(PurchaseOrder)
        .where(PurchaseOrder.id == order_id)
        .options(selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku))
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _date(value: str, label: str, required: bool = False) -> date | None:
    value = (value or "").strip()
    if not value:
        if required:
            raise OrderError(f"Please enter the {label}.")
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise OrderError(f"The {label} isn't a valid date.") from exc


def _header_values(order: PurchaseOrder) -> dict[str, str]:
    def text(value) -> str:
        return "" if value is None else str(value)

    return {
        "supplier_id": text(order.supplier_id),
        "order_date": text(order.order_date),
        "currency": order.currency,
        "status": order.status,
        "deposit_type": order.deposit_type or "percent",
        "deposit_value": plain_number(order.deposit_value),
        "deposit_paid_date": text(order.deposit_paid_date),
        "balance_paid_date": text(order.balance_paid_date),
        "expected_ready_date": text(order.expected_ready_date),
        "notes": order.notes or "",
        "packaging_notes": order.packaging_notes or "",
    }


def _line_values(order: PurchaseOrder) -> list[dict[str, str]]:
    def text(value) -> str:
        return plain_number(value)

    return [
        {
            "sku": str(line.sku_id), "units": str(line.units), "price": text(line.unit_price),
            "per_carton": text(line.units_per_carton), "length": text(line.carton_length_cm),
            "width": text(line.carton_width_cm), "height": text(line.carton_height_cm),
            "weight": text(line.carton_weight_kg), "uk": text(line.split_amazon_uk),
            "fr": text(line.split_amazon_fr), "private": text(line.split_private_uk),
        }
        for line in order.lines
    ]


def status_choices(order: PurchaseOrder | None) -> dict[str, str]:
    """Statuses an admin can pick (Shipped is automatic, so only shown when it's current)."""
    current = order.status if order else None
    return {k: v for k, v in ORDER_STATUSES.items() if k in MANUAL_ORDER_STATUSES or k == current}


def check_status_choice(order: PurchaseOrder | None, status: str) -> None:
    if status == "shipped" and (order is None or order.status != "shipped"):
        raise OrderError("Shipped is set automatically once every unit is on a shipment.")
    if status not in status_choices(order):
        raise OrderError("Choose a status.")
    has_shipments = order is not None and any(s.status != "cancelled" for s in order.shipments)
    if status in ("draft", "cancelled") and has_shipments:
        raise OrderError(f"This order has shipments, so it can't go back to {ORDER_STATUSES[status].lower()}. Cancel its shipments first.")


def check_shipped_units(order: PurchaseOrder, lines) -> None:
    """An order can't have fewer units of a SKU than are already on its shipments."""
    if order.id is None:
        return
    new_units: dict[int, int] = {}
    for line in lines:
        new_units[line.sku_id] = new_units.get(line.sku_id, 0) + line.units
    names = {line.sku_id: line.sku.seller_sku for line in order.lines}
    for sku_id, shipped in shipped_by_sku(order).items():
        if new_units.get(sku_id, 0) < shipped:
            raise OrderError(
                f"{names.get(sku_id, 'A SKU')}: {shipped:,} units are already on shipments, "
                "so the order can't have fewer."
            )


def _form_page(
    request: Request,
    db: Session,
    order: PurchaseOrder | None,
    header: dict[str, str],
    lines: list[dict[str, str]],
    error: str | None = None,
):
    sku_ids = {int(line["sku"]) for line in lines if line.get("sku", "").isdigit()}
    supplier_id = int(header["supplier_id"]) if header.get("supplier_id", "").isdigit() else None
    return templates.TemplateResponse(
        request,
        "order_form.html",
        {
            "order": order,
            "h": header,
            "lines": lines or [dict.fromkeys(LINE_FIELDS, "")],
            "skus": _orderable_skus(db, sku_ids),
            "suppliers": _goods_suppliers(db, supplier_id),
            "statuses": status_choices(order),
            "currencies": CURRENCIES,
            "symbols": CURRENCY_SYMBOLS,
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _save(db: Session, order: PurchaseOrder, form: OrderForm, user: User, is_new: bool) -> list[tuple[str, bytes]]:
    """Check everything first, then write it onto `order`. Raises OrderError on a mistake.

    Returns the checked attachment files, saved once the order has an id.
    """
    h = form.header
    supplier = db.get(Supplier, int(h["supplier_id"])) if h["supplier_id"].isdigit() else None
    if supplier is None or supplier.type != "goods":
        raise OrderError("Choose a supplier.")
    if not supplier.active and supplier.id != order.supplier_id:
        raise OrderError(f"{supplier.name} is deactivated; choose an active supplier.")
    order_date = _date(h["order_date"], "order date", required=True)
    currency = h["currency"] or supplier.default_currency or "USD"
    if currency not in CURRENCIES:
        raise OrderError("Choose a currency.")
    check_status_choice(order, h["status"])
    allowed = {s.id for s in _orderable_skus(db, {line.sku_id for line in order.lines})}
    lines = parse_lines(form.lines, allowed)
    check_shipped_units(order, lines)
    deposit_type = h["deposit_type"] if h["deposit_type"] in ("percent", "amount") else "percent"
    deposit_value = _decimal(h["deposit_value"], "Deposit")
    total = sum((line.units * line.unit_price for line in lines), start=0)
    check_deposit(deposit_type, deposit_value, total)
    deposit_paid = _date(h["deposit_paid_date"], "deposit paid date")
    balance_paid = _date(h["balance_paid_date"], "balance paid date")
    check_payment_dates(order_date, deposit_paid, balance_paid)
    ready = _date(h["expected_ready_date"], "expected ready date") or default_ready_date(order_date, supplier)
    files = []
    for upload in form.files:
        data = upload.file.read(10 * 1024 * 1024 + 1)
        check_attachment(upload.filename or "", data)
        files.append((upload.filename or "file", data))

    # All good: write it.
    if is_new:
        order.year = order_date.year
        order.seq, order.po_number = next_po_number(db, order.year)
        order.created_by = user.id
    order.supplier_id = supplier.id
    order.order_date = order_date
    order.currency = currency
    order.deposit_type = deposit_type if deposit_value is not None else None
    order.deposit_value = deposit_value
    order.deposit_paid_date = deposit_paid
    order.balance_paid_date = balance_paid
    order.expected_ready_date = ready
    order.notes = h["notes"].strip() or None
    order.packaging_notes = h["packaging_notes"].strip() or None
    apply_lines(order, lines)
    set_status(db, order, h["status"], user)
    update_order_status(order)  # e.g. Shipped if every unit is already on shipments
    return files


# ---------------------------------------------------------------- list


@router.get("")
def orders_page(
    request: Request,
    q: str = "",
    status: str = "",
    supplier: str = "",
    sku_id: int | None = None,
    open: bool = False,
    db: Session = Depends(get_db),
):
    stmt = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku),
            selectinload(PurchaseOrder.supplier),
        )
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc())
    )
    if q.strip():
        like = q.strip()
        stmt = stmt.where(
            or_(
                PurchaseOrder.po_number.icontains(like, autoescape=True),
                PurchaseOrder.lines.any(PurchaseOrderLine.sku.has(Sku.seller_sku.icontains(like, autoescape=True))),
            )
        )
    if status in ORDER_STATUSES:
        stmt = stmt.where(PurchaseOrder.status == status)
    if supplier.isdigit():
        stmt = stmt.where(PurchaseOrder.supplier_id == int(supplier))
    sku = db.get(Sku, sku_id) if sku_id else None
    if sku:
        stmt = stmt.where(PurchaseOrder.lines.any(PurchaseOrderLine.sku_id == sku.id))
    if open:
        stmt = stmt.where(PurchaseOrder.status.in_(PRODUCTION_STATUSES))
    return templates.TemplateResponse(
        request,
        "orders.html",
        {
            "orders": db.scalars(stmt).all(),
            "q": q,
            "status": status,
            "supplier": supplier,
            "sku": sku,
            "open": open,
            "statuses": ORDER_STATUSES,
            "suppliers": db.scalars(select(Supplier).where(Supplier.type == "goods").order_by(Supplier.name)).all(),
            "symbols": CURRENCY_SYMBOLS,
        },
    )


# ---------------------------------------------------------------- create / edit


@router.get("/new")
def new_order_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require("edit_orders"))):
    header = dict.fromkeys(HEADER_FIELDS, "")
    header.update(order_date=local_today().isoformat(), status="draft", deposit_type="percent")
    return _form_page(request, db, None, header, [])


@router.post("/new")
def create_order(
    request: Request,
    form: OrderForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_orders")),
):
    order = PurchaseOrder()
    try:
        files = _save(db, order, form, user, is_new=True)
    except OrderError as exc:
        return _form_page(request, db, None, form.header, form.line_rows(), str(exc))
    db.add(order)
    db.flush()
    for filename, data in files:
        save_attachment(order, filename, data, user)
    flash(request, f"Created {order.po_number}.")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.get("/{order_id}/edit")
def edit_order_page(
    order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("edit_orders"))
):
    order = _get_order(db, order_id)
    return _form_page(request, db, order, _header_values(order), _line_values(order))


@router.post("/{order_id}/edit")
def edit_order(
    order_id: int,
    request: Request,
    form: OrderForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_orders")),
):
    order = _get_order(db, order_id)
    try:
        files = _save(db, order, form, user, is_new=False)
    except OrderError as exc:
        db.rollback()
        return _form_page(request, db, _get_order(db, order_id), form.header, form.line_rows(), str(exc))
    for filename, data in files:
        save_attachment(order, filename, data, user)
    flash(request, f"Saved {order.po_number}.")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- order page and actions


@router.get("/{order_id}")
def order_page(order_id: int, request: Request, db: Session = Depends(get_db)):
    order = _get_order(db, order_id)
    today = local_today()
    return templates.TemplateResponse(
        request,
        "order.html",
        {
            "order": order,
            "statuses": status_choices(order),
            "symbols": CURRENCY_SYMBOLS,
            "today": today,
            "can_ship": order.status in SHIPPABLE_ORDER_STATUSES and order.remaining_units > 0,
            "arrivals": {s.id: arrival_note(s.eta, today) for s in order.shipments},
        },
    )


@router.post("/{order_id}/status")
def change_status(
    order_id: int,
    request: Request,
    status: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_orders")),
):
    order = _get_order(db, order_id)
    try:
        check_status_choice(order, status)
        changed = set_status(db, order, status, user)
        update_order_status(order)
    except OrderError as exc:
        flash(request, str(exc), "error")
    else:
        if changed:
            flash(request, f"{order.po_number} is now {order.status_label.lower()}.")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/delete")
def delete_order(
    order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("edit_orders"))
):
    order = _get_order(db, order_id)
    if order.status != "draft":
        flash(request, "Only draft orders can be deleted. Cancel it instead.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    if order.shipments:
        flash(request, "This order has shipments (even if cancelled), so it's kept. Cancel it instead.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    for attachment in order.attachments:
        delete_attachment_file(attachment)
    db.delete(order)
    flash(request, f"Deleted draft {order.po_number}.")
    return RedirectResponse("/orders", status_code=303)


@router.post("/{order_id}/attachments")
def add_attachments(
    order_id: int,
    request: Request,
    attachments: list[UploadFile] = File([]),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_orders")),
):
    order = _get_order(db, order_id)
    files = [f for f in attachments if f.filename]
    try:
        checked = []
        for upload in files:
            data = upload.file.read(10 * 1024 * 1024 + 1)
            check_attachment(upload.filename or "", data)
            checked.append((upload.filename or "file", data))
        if not checked:
            raise OrderError("Choose a file to attach.")
    except OrderError as exc:
        flash(request, str(exc), "error")
    else:
        for filename, data in checked:
            save_attachment(order, filename, data, user)
        flash(request, f"Attached {len(checked)} file{'s' if len(checked) != 1 else ''}.")
    return RedirectResponse(f"/orders/{order.id}#attachments", status_code=303)


def _get_attachment(db: Session, order_id: int, attachment_id: int) -> PurchaseOrderAttachment:
    attachment = db.get(PurchaseOrderAttachment, attachment_id)
    if attachment is None or attachment.order_id != order_id:
        raise HTTPException(status_code=404, detail="File not found")
    return attachment


@router.get("/{order_id}/attachments/{attachment_id}")
def download_attachment(order_id: int, attachment_id: int, db: Session = Depends(get_db)):
    attachment = _get_attachment(db, order_id, attachment_id)
    path = attachment_path(attachment)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=attachment.content_type,
        filename=attachment.filename,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.post("/{order_id}/attachments/{attachment_id}/delete")
def delete_attachment(
    order_id: int,
    attachment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_orders")),
):
    attachment = _get_attachment(db, order_id, attachment_id)
    delete_attachment_file(attachment)
    db.delete(attachment)
    flash(request, f"Removed {attachment.filename}.")
    return RedirectResponse(f"/orders/{order_id}#attachments", status_code=303)
