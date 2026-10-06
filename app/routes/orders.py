"""Orders tab: purchase orders to goods suppliers (PLAN.md sections 6 and 9).

An order moves through stages, each by an action that is confirmed and logged:
Finding supplier (New order) -> In production (Move to production, then Submit order)
-> Ready for shipment (Mark ready for shipment) -> Completed (Mark as completed); Cancel
from the first two. Everything that happens is recorded in the order's activity log.

Who can do what (enforced here, controls hidden in the pages):
- everyone runs the whole process on any order (create, submit, mark ready, complete,
  edit, attach files); once an order is submitted, inventory managers can't change unit
  prices, currency, supplier, incoterm, deposit or payment dates (read-only for them);
- admins also edit those, cancel orders, remove attachments and change status forwards;
- super admins also move status backwards and delete orders.

DDP orders list their delivery destinations (address, FBA shipment ID, units per SKU) on the
same form; each is received on the order page. The order's Asana task gets a comment at
every stage (services/asana.py).
"""
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, require
from app.db import get_db
from app.models import (
    AMAZON_DESTINATIONS,
    CURRENCIES,
    CURRENCY_SYMBOLS,
    INCOTERMS,
    ORDER_STATUSES,
    PRODUCTION_STATUSES,
    SHIPMENT_DESTINATIONS,
    PurchaseOrder,
    PurchaseOrderAttachment,
    PurchaseOrderLine,
    Sku,
    Supplier,
    User,
    is_backwards,
)
from app.routes.shipments import posted_form
from app.services import agreement, asana, ddp
from app.services.accounts import can
from app.services.activity import log, order_changes, order_snapshot
from app.services.addresses import company_address
from app.services.company import get_profile, missing_labels
from app.services.labels import LABEL_HEADER, PACKAGING_NOTES, label_line, label_notes
from app.services.orders import (
    LineForm,
    OrderError,
    _decimal,
    _int,
    apply_lines,
    attachment_path,
    can_edit_commercials,
    can_submit,
    check_attachment,
    check_deposit,
    check_payment_dates,
    check_status_change,
    delete_attachment_file,
    move,
    next_po_number,
    parse_lines,
    plain_number,
    save_attachment,
    set_status,
)
from app.services.sales import local_today
from app.services.shipments import (
    SHIPPABLE_ORDER_STATUSES,
    all_received,
    arrival_note,
    default_eta,
    reverse_order_storage,
    shipped_by_sku,
)
from app.services.skus import listed_skus
from app.templating import flash, templates

router = APIRouter(prefix="/orders", dependencies=[Depends(current_user)])

HEADER_FIELDS = (
    "supplier_id", "order_date", "currency", "deposit_type", "deposit_value",
    "deposit_paid_date", "balance_paid_date", "expected_ready_date", "notes", "packaging_notes",
    "label_notes", "incoterm", "free_delivery", "customisation", "labelling_fee", "platform_fee",
)
LINE_FIELDS = ("sku", "units", "price", "per_carton", "length", "width", "height", "weight", "uk", "fr", "private")
NEW_FIELDS = ("assignee_id", "target_unit_price", "target_date", "notes")
AGREEMENT_STATUSES = ("in_production", "ready_for_shipment", "completed")
EDITABLE_DETAIL_STATUSES = ("in_production", "ready_for_shipment")
MAX_TEXT = 5000
TIMELINE_SHOWN = 8  # newest entries shown before "Show all"


class OrderForm:
    """The full order form (Stage 2: Move to production, and Edit later). Lines come as one
    list per field."""

    def __init__(
        self,
        supplier_id: str = Form(""),
        order_date: str = Form(""),
        currency: str = Form(""),
        deposit_type: str = Form("percent"),
        deposit_value: str = Form(""),
        deposit_paid_date: str = Form(""),
        balance_paid_date: str = Form(""),
        expected_ready_date: str = Form(""),
        notes: str = Form(""),
        packaging_notes: str = Form(""),
        label_notes: str = Form(""),
        incoterm: str = Form(""),
        free_delivery: str = Form(""),
        customisation: str = Form(""),
        labelling_fee: str = Form(""),
        platform_fee: str = Form(""),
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
            "supplier_id": supplier_id, "order_date": order_date, "currency": currency,
            "deposit_type": deposit_type, "deposit_value": deposit_value,
            "deposit_paid_date": deposit_paid_date, "balance_paid_date": balance_paid_date,
            "expected_ready_date": expected_ready_date, "notes": notes, "packaging_notes": packaging_notes,
            "label_notes": label_notes, "incoterm": incoterm, "free_delivery": free_delivery,
            "customisation": customisation, "labelling_fee": labelling_fee, "platform_fee": platform_fee,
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


class NewOrderForm:
    """The short form (Stage 1: New order): SKUs and units, who finds the supplier, targets."""

    def __init__(
        self,
        assignee_id: str = Form(""),
        target_unit_price: str = Form(""),
        target_date: str = Form(""),
        notes: str = Form(""),
        line_sku: list[str] = Form([]),
        line_units: list[str] = Form([]),
    ):
        self.values = {
            "assignee_id": assignee_id, "target_unit_price": target_unit_price,
            "target_date": target_date, "notes": notes,
        }
        self.lines = LineForm(sku=line_sku, units=line_units)

    def line_rows(self) -> list[dict[str, str]]:
        count = max(len(self.lines.sku), len(self.lines.units))
        return [
            {
                "sku": self.lines.sku[i] if i < len(self.lines.sku) else "",
                "units": self.lines.units[i] if i < len(self.lines.units) else "",
            }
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


def _assignable_users(db: Session, include_id: int | None = None) -> list[User]:
    """Active users who can log in (plus the current assignee, so editing still works)."""
    stmt = select(User).where(
        or_(User.is_active.is_(True) & User.password_hash.is_not(None), User.id == (include_id or -1))
    )
    return sorted(db.scalars(stmt), key=lambda u: (u.name or u.email).lower())


def _get_order(db: Session, order_id: int) -> PurchaseOrder:
    order = db.scalar(
        select(PurchaseOrder)
        .where(PurchaseOrder.id == order_id)
        .options(selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku))
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _forbidden() -> HTTPException:
    return HTTPException(status_code=403, detail="Not allowed")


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


def _log_changes(db: Session, order: PurchaseOrder, before: dict, user: User) -> None:
    """One activity entry per changed value (old → new)."""
    db.flush()  # so new lines know their SKU
    db.refresh(order, ["lines", "ddp_destinations"])
    for message in order_changes(before, order_snapshot(order)):
        log(order, "change", message, user)


def _header_values(db: Session, order: PurchaseOrder) -> dict[str, str]:
    def text(value) -> str:
        return "" if value is None else str(value)

    values = {
        "supplier_id": text(order.supplier_id),
        # A new order has no order date or currency yet: today, and USD.
        "order_date": text(order.order_date or local_today()),
        "currency": order.currency or "USD",  # USD unless changed (picking a supplier can change it)
        "deposit_type": order.deposit_type or "percent",
        "deposit_value": plain_number(order.deposit_value),
        "deposit_paid_date": text(order.deposit_paid_date),
        "balance_paid_date": text(order.balance_paid_date),
        "expected_ready_date": text(order.expected_ready_date),
        "notes": order.notes or "",
        # Pre-filled until someone writes their own (the form keeps label notes in step with the lines).
        "packaging_notes": order.packaging_notes or PACKAGING_NOTES,
        "label_notes": order.label_notes or label_notes(line.sku for line in order.lines),
        "incoterm": order.incoterm or "",
        "free_delivery": {True: "yes", False: "no"}.get(order.free_delivery_to_forwarder, ""),
        "customisation": order.customisation or "",
        "labelling_fee": plain_number(order.labelling_fee) or "0",
        "platform_fee": plain_number(order.platform_fee) or "0",
    }
    return values


def _ddp_rows(db: Session, order: PurchaseOrder) -> list[dict]:
    """The DDP delivery destinations for the form: saved ones, or from the planned split."""
    return ddp.default_rows(order, company_address(get_profile(db)))


def _line_values(order: PurchaseOrder) -> list[dict[str, str]]:
    return [
        {
            "sku": str(line.sku_id), "units": str(line.units), "price": plain_number(line.unit_price),
            "per_carton": plain_number(line.units_per_carton), "length": plain_number(line.carton_length_cm),
            "width": plain_number(line.carton_width_cm), "height": plain_number(line.carton_height_cm),
            "weight": plain_number(line.carton_weight_kg), "uk": plain_number(line.split_amazon_uk),
            "fr": plain_number(line.split_amazon_fr), "private": plain_number(line.split_private_uk),
        }
        for line in order.lines
    ]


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


def _details_page(
    request: Request,
    db: Session,
    order: PurchaseOrder,
    mode: str,
    header: dict[str, str],
    lines: list[dict[str, str]],
    user: User,
    ddp_rows: list[dict],
    error: str | None = None,
):
    """The full form. mode: "submit" (Move to production) or "edit" (later stages)."""
    sku_ids = {int(line["sku"]) for line in lines if line.get("sku", "").isdigit()}
    supplier_id = int(header["supplier_id"]) if header.get("supplier_id", "").isdigit() else None
    skus = _orderable_skus(db, sku_ids)
    by_id = {s.id: s for s in skus}
    # DDP: units per SKU for each delivery destination, for the SKUs on the order's lines.
    ddp_skus = []
    for sku_id in dict.fromkeys(int(line["sku"]) for line in lines if line.get("sku", "").isdigit()):
        if sku_id in by_id:
            ddp_skus.append(by_id[sku_id])
    # Received destinations are shown but can't change (they always come from the order).
    received_ids = {str(d.id) for d in order.ddp_destinations if d.received}
    ddp_rows = [row for row in ddp_rows if row.get("id") not in received_ids]
    ddp_rows += [ddp.row_for(d, 100 + i) for i, d in enumerate(order.ddp_destinations) if d.received]
    return templates.TemplateResponse(
        request,
        "order_form.html",
        {
            "order": order,
            "mode": mode,
            # Inventory managers see the agreed commercial terms read-only once it's submitted.
            "locked": not can_edit_commercials(user, order),
            "incoterms": INCOTERMS,
            "destinations": SHIPMENT_DESTINATIONS,
            "amazon_destinations": AMAZON_DESTINATIONS,
            "ddp_rows": ddp_rows,
            "ddp_skus": ddp_skus,
            "company_address": company_address(get_profile(db)),
            "h": header,
            "lines": lines or [dict.fromkeys(LINE_FIELDS, "")],
            "skus": skus,
            "sku_labels": {s.id: label_line(s) for s in skus},
            "label_header": LABEL_HEADER,
            "suppliers": _goods_suppliers(db, supplier_id),
            "currencies": CURRENCIES,
            "symbols": CURRENCY_SYMBOLS,
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _new_page(
    request: Request,
    db: Session,
    order: PurchaseOrder | None,
    values: dict[str, str],
    lines: list[dict[str, str]],
    error: str | None = None,
):
    """The short form: a new order, or changing one that's still finding a supplier."""
    sku_ids = {int(line["sku"]) for line in lines if line.get("sku", "").isdigit()}
    assignee_id = int(values["assignee_id"]) if values.get("assignee_id", "").isdigit() else None
    return templates.TemplateResponse(
        request,
        "order_new.html",
        {
            "order": order,
            "v": values,
            "lines": lines or [{"sku": "", "units": ""}],
            "skus": _orderable_skus(db, sku_ids),
            "users": _assignable_users(db, assignee_id),
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _save_new(db: Session, order: PurchaseOrder, form: NewOrderForm, user: User) -> None:
    """Check and write the short form onto `order`. Raises OrderError on a mistake."""
    v = form.values
    assignee = db.get(User, int(v["assignee_id"])) if v["assignee_id"].isdigit() else None
    if assignee is None:
        raise OrderError("Choose who will find the supplier.")
    if assignee.id != order.assignee_id and not (assignee.is_active and assignee.password_hash):
        raise OrderError(f"{assignee.name or assignee.email} can't log in, so can't be assigned.")
    allowed = {s.id for s in _orderable_skus(db, {line.sku_id for line in order.lines})}
    lines = parse_lines(form.lines, allowed, require_price=False)
    check_shipped_units(order, lines)
    target_price = _decimal(v["target_unit_price"], "Target unit price")
    target_date = _date(v["target_date"], "target date")
    if len(v["notes"]) > MAX_TEXT:
        raise OrderError("The notes are too long.")

    # Keep what's already known about a SKU (price, packing, split) when only units change.
    known = {line.sku_id: line for line in order.lines}
    for line in lines:
        old = known.get(line.sku_id)
        if old is not None:
            for name in vars(line):
                if name not in ("sku_id", "units") and getattr(line, name) is None:
                    setattr(line, name, getattr(old, name))
    order.assignee_id = assignee.id
    order.assignee = assignee
    order.target_unit_price = target_price
    order.target_date = target_date
    order.notes = v["notes"].strip() or None
    apply_lines(order, lines)


def _save_details(
    db: Session, order: PurchaseOrder, form: OrderForm, user: User, commercial: bool, ddp_raw: list[dict]
) -> list[tuple[str, bytes]]:
    """Check and write the full form onto `order` (status untouched). Raises OrderError.

    `commercial=False` (inventory managers, once submitted): the supplier, currency, incoterm,
    unit prices, fees, deposit and payment dates stay as they are, whatever was posted, and
    SKUs can't be added or removed (they'd need a price). `ddp_raw`: the posted DDP delivery
    destinations (ddp.read_rows). Returns the checked attachment files.
    """
    h = form.header
    allowed = {s.id for s in _orderable_skus(db, {line.sku_id for line in order.lines})}
    if commercial:
        supplier = db.get(Supplier, int(h["supplier_id"])) if h["supplier_id"].isdigit() else None
        if supplier is None or supplier.type != "goods":
            raise OrderError("Choose a supplier.")
        if not supplier.active and supplier.id != order.supplier_id:
            raise OrderError(f"{supplier.name} is deactivated; choose an active supplier.")
        currency = h["currency"]
        if currency not in CURRENCIES:
            raise OrderError("Choose a currency.")
        lines = parse_lines(form.lines, allowed)  # every line needs a unit price here
        incoterm = h["incoterm"]
        if incoterm not in INCOTERMS:
            raise OrderError("Choose an incoterm: EXW, FOB or DDP.")
        free_delivery = {"yes": True, "no": False}.get(h["free_delivery"]) if incoterm == "EXW" else None
        deposit_type = h["deposit_type"] if h["deposit_type"] in ("percent", "amount") else "percent"
        deposit_value = _decimal(h["deposit_value"], "Deposit")
        deposit_paid = _date(h["deposit_paid_date"], "deposit paid date")
        balance_paid = _date(h["balance_paid_date"], "balance paid date")
        labelling_fee = _decimal(h["labelling_fee"], "Labelling fee") or Decimal("0")
        platform_fee = _decimal(h["platform_fee"], "Platform fee") or Decimal("0")
    else:
        supplier, currency, incoterm = order.supplier, order.currency, order.incoterm
        free_delivery = order.free_delivery_to_forwarder
        deposit_type, deposit_value = order.deposit_type or "percent", order.deposit_value
        deposit_paid, balance_paid = order.deposit_paid_date, order.balance_paid_date
        labelling_fee, platform_fee = order.labelling_fee or Decimal("0"), order.platform_fee or Decimal("0")
        lines = parse_lines(form.lines, allowed, require_price=False)
        prices = {line.sku_id: line.unit_price for line in order.lines}
        if {line.sku_id for line in lines} != set(prices):
            raise OrderError("Only admins can add or remove SKUs once an order is submitted (their prices are agreed).")
        for line in lines:
            line.unit_price = prices[line.sku_id]
    order_date = _date(h["order_date"], "order date", required=True)
    check_shipped_units(order, lines)
    # The order total includes the fees, so the deposit and balance do too.
    total = sum((line.units * line.unit_price for line in lines), start=0) + labelling_fee + platform_fee
    check_deposit(deposit_type, deposit_value, total)
    check_payment_dates(order_date, deposit_paid, balance_paid)
    ready = _date(h["expected_ready_date"], "expected ready date")
    for name, label in (("customisation", "Customisation"), ("notes", "Notes"),
                        ("packaging_notes", "Packaging notes"), ("label_notes", "Label notes")):
        if len(h[name]) > MAX_TEXT:
            raise OrderError(f"{label}: too long (5,000 characters at most).")
    # DDP: the supplier delivers, so the order lists where: address, FBA ID, units per SKU.
    destinations = None
    if incoterm == "DDP":
        sku_ids = {line.sku_id for line in lines}
        received_ids = {str(d.id) for d in order.ddp_destinations if d.received}  # these can't change
        destinations = [
            ddp.parse_row(raw, n, sku_ids) for n, raw in enumerate(ddp_raw, 1) if raw["id"] not in received_ids
        ]
        ordered: dict[int, int] = {}
        for line in lines:
            ordered[line.sku_id] = ordered.get(line.sku_id, 0) + line.units
        names = {s.id: s.seller_sku for s in db.scalars(select(Sku).where(Sku.id.in_(sku_ids)))}
        ddp.check_destinations(ordered, names, destinations, ddp.received_units_by_sku(order))
    elif any(d.received for d in order.ddp_destinations):
        raise OrderError("Some delivery destinations have been received, so the incoterm can't change from DDP.")
    files = []
    for upload in form.files:
        data = upload.file.read(10 * 1024 * 1024 + 1)
        check_attachment(upload.filename or "", data)
        files.append((upload.filename or "file", data))

    # All good: write it.
    order.supplier_id = supplier.id
    order.supplier = supplier
    order.order_date = order_date
    order.currency = currency
    order.deposit_type = deposit_type if deposit_value is not None else None
    order.deposit_value = deposit_value
    order.deposit_paid_date = deposit_paid
    order.balance_paid_date = balance_paid
    order.expected_ready_date = ready
    order.notes = h["notes"].strip() or None
    order.packaging_notes = h["packaging_notes"].strip() or None
    order.label_notes = h["label_notes"].strip() or None
    order.incoterm = incoterm
    order.free_delivery_to_forwarder = free_delivery
    order.customisation = h["customisation"].strip() or None
    order.labelling_fee = labelling_fee
    order.platform_fee = platform_fee
    apply_lines(order, lines)
    if destinations is not None:
        ddp.apply_destinations(order, destinations)
    else:
        ddp.clear_destinations(order)
    return files


def _attach(order: PurchaseOrder, files: list[tuple[str, bytes]], user: User) -> None:
    for filename, data in files:
        save_attachment(order, filename, data, user)
        log(order, "attachment", f"Attached {filename}", user)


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
            selectinload(PurchaseOrder.assignee),
        )
        .order_by(PurchaseOrder.id.desc())  # newest first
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


# ---------------------------------------------------------------- Stage 1: new order


@router.get("/new")
def new_order_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require("create_orders"))):
    return _new_page(request, db, None, dict.fromkeys(NEW_FIELDS, ""), [])


@router.post("/new")
def create_order(
    request: Request,
    form: NewOrderForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("create_orders")),
):
    order = PurchaseOrder()
    try:
        _save_new(db, order, form, user)
    except OrderError as exc:
        return _new_page(request, db, None, form.values, form.line_rows(), str(exc))
    order.year = local_today().year
    order.seq, order.po_number = next_po_number(db, order.year)
    order.created_by = user.id
    # Logged before the first flush: the status column's default would otherwise make
    # set_status think nothing changed.
    skus = ", ".join(f"{db.get(Sku, line.sku_id).seller_sku} × {line.units:,}" for line in order.lines)
    assignee = db.get(User, order.assignee_id)
    log(order, "created", f"Order created: {skus}; {assignee.name or assignee.email} to find the supplier", user)
    set_status(db, order, "finding_supplier", user)
    db.add(order)
    db.flush()
    problem = asana.create_task(order)
    if order.asana_task_url:
        log(order, "asana", "Asana task created" + (f" ({problem})" if problem else ""), user)
        flash(request, f"Created {order.po_number}." + (f" {problem}" if problem else ""))
    else:
        log(order, "asana", f"No Asana task: {problem}", user)
        flash(request, f"Created {order.po_number}, but no Asana task was made: {problem}", "error")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- Stage 2: move to production


@router.get("/{order_id}/submit")
def submit_order_page(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    order = _get_order(db, order_id)
    if not can_submit(user, order):
        raise _forbidden()
    return _details_page(
        request, db, order, "submit", _header_values(db, order), _line_values(order), user, _ddp_rows(db, order)
    )


def _asana(order: PurchaseOrder, comment: str | None, user: User) -> str | None:
    """Comment on the order's Asana task and bring it up to date. A failure never stops
    anything: it's logged, shown, and Retry Asana sends it later."""
    warning = asana.update(order, comment)
    if warning:
        log(order, "asana", warning, user)
    return warning


def _done(request: Request, message: str, warning: str | None) -> None:
    flash(request, f"{message} {warning}" if warning else message, "error" if warning else "ok")


def _who(user: User) -> str:
    return user.name or user.email


@router.post("/{order_id}/submit")
def submit_order(
    order_id: int,
    request: Request,
    form: OrderForm = Depends(),
    posted: dict = Depends(posted_form),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    order = _get_order(db, order_id)
    if not can_submit(user, order):
        raise _forbidden()
    before = order_snapshot(order)
    ddp_raw = ddp.read_rows(posted)
    try:
        files = _save_details(db, order, form, user, commercial=True, ddp_raw=ddp_raw)
        move(order, "submit", user)
    except OrderError as exc:
        db.rollback()
        return _details_page(
            request, db, _get_order(db, order_id), "submit", form.header, form.line_rows(), user, ddp_raw, str(exc)
        )
    _log_changes(db, order, before, user)
    _attach(order, files, user)
    warning = _asana(order, asana.submitted_comment(order, _who(user)), user)
    _done(request, f"{order.po_number} is now in production.", warning)
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- edit


@router.get("/{order_id}/edit")
def edit_order_page(
    order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("work_orders"))
):
    order = _get_order(db, order_id)
    if order.status == "finding_supplier":
        values = {
            "assignee_id": str(order.assignee_id or ""),
            "target_unit_price": plain_number(order.target_unit_price),
            "target_date": str(order.target_date or ""),
            "notes": order.notes or "",
        }
        return _new_page(request, db, order, values, [{"sku": str(x.sku_id), "units": str(x.units)} for x in order.lines])
    if order.status not in EDITABLE_DETAIL_STATUSES:
        flash(request, f"{order.status_label} orders can't be edited.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    return _details_page(
        request, db, order, "edit", _header_values(db, order), _line_values(order), user, _ddp_rows(db, order)
    )


@router.post("/{order_id}/edit")
def edit_order(
    order_id: int,
    request: Request,
    form: OrderForm = Depends(),
    posted: dict = Depends(posted_form),
    db: Session = Depends(get_db),
    user: User = Depends(require("work_orders")),
):
    """Changing an order's details once it's in production or ready for shipment."""
    order = _get_order(db, order_id)
    if order.status not in EDITABLE_DETAIL_STATUSES:
        flash(request, f"{order.status_label} orders can't be edited here.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    before = order_snapshot(order)
    ddp_raw = ddp.read_rows(posted)
    try:
        files = _save_details(db, order, form, user, commercial=can_edit_commercials(user, order), ddp_raw=ddp_raw)
    except OrderError as exc:
        db.rollback()
        return _details_page(
            request, db, _get_order(db, order_id), "edit", form.header, form.line_rows(), user, ddp_raw, str(exc)
        )
    _log_changes(db, order, before, user)
    _attach(order, files, user)
    warning = _asana(order, None, user) if order.is_ddp else None  # keeps the task's Deliveries up to date
    _done(request, f"Saved {order.po_number}.", warning)
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/edit-new")
def edit_new_order(
    order_id: int,
    request: Request,
    form: NewOrderForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("work_orders")),
):
    order = _get_order(db, order_id)
    if order.status != "finding_supplier":
        flash(request, "This order has moved on; use Edit again.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    before = order_snapshot(order)
    try:
        _save_new(db, order, form, user)
    except OrderError as exc:
        db.rollback()
        return _new_page(request, db, _get_order(db, order_id), form.values, form.line_rows(), str(exc))
    _log_changes(db, order, before, user)
    flash(request, f"Saved {order.po_number}.")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- order page and stage actions


@router.get("/{order_id}")
def order_page(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    order = _get_order(db, order_id)
    today = local_today()
    company = get_profile(db)
    timeline = sorted(order.activity, key=lambda a: (a.created_at is not None, a.created_at, a.id), reverse=True)
    backwards_ok = can(user, "move_order_backwards")
    return templates.TemplateResponse(
        request,
        "order.html",
        {
            "order": order,
            "symbols": CURRENCY_SYMBOLS,
            "today": today,
            "can_work": can(user, "work_orders"),
            "can_cancel": can(user, "cancel_orders"),
            "can_change_status": can(user, "change_order_status"),
            "can_delete": can(user, "delete_orders"),
            "can_remove_attachments": can(user, "remove_attachments"),
            "can_ship_orders": can(user, "edit_shipments"),
            # Change status: admins forwards only (and to Cancelled); super admins anywhere.
            "status_choices": {
                k: v for k, v in ORDER_STATUSES.items() if backwards_ok or not is_backwards(order.status, k)
            },
            "incoterms": INCOTERMS,
            "destinations": SHIPMENT_DESTINATIONS,
            "can_submit": can_submit(user, order),
            # Retry Asana: no task yet, or something that didn't reach it.
            "asana_waiting": len(asana.pending_comments(order)),
            "can_retry_asana": can(user, "work_orders") and (
                not order.asana_task_url or bool(order.asana_error) or bool(order.asana_pending)
            ),
            # DDP: the supplier delivers, so there are no shipments to create.
            "can_ship": order.status in SHIPPABLE_ORDER_STATUSES and not order.is_ddp and order.remaining_units > 0,
            "all_received": order.status == "ready_for_shipment" and (
                order.ddp_all_received if order.is_ddp else all_received(order)
            ),
            "can_receive_ddp": can(user, "work_orders") and order.status in ("ready_for_shipment", "completed"),
            "has_agreement": order.status in AGREEMENT_STATUSES,
            "company_missing": missing_labels(company),
            "arrivals": {s.id: arrival_note(s.eta, today) for s in order.shipments},
            "ddp_arrival": arrival_note(order.ddp_eta, today) if order.is_ddp and order.ddp_eta else None,
            "default_eta": default_eta(today),
            "timeline": timeline,
            "timeline_shown": TIMELINE_SHOWN,
        },
    )


def _action(request: Request, db: Session, order_id: int, action: str, user: User, done: str):
    """Mark as completed and Cancel (each confirmed in the browser first)."""
    order = _get_order(db, order_id)
    old = order.status
    try:
        move(order, action, user)
    except OrderError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    db.flush()
    if order.status == "completed":
        comment = asana.completed_comment(order, _who(user))
    else:
        comment = asana.status_comment(order, old, _who(user))
    warning = _asana(order, comment, user)
    if not warning and order.asana_task_gid and order.status in asana.DONE_STATUSES:
        log(order, "asana", "Asana task completed", user)
    _done(request, done.format(po=order.po_number), warning)
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/ready")
def mark_ready(
    order_id: int,
    request: Request,
    ddp_dispatch_date: str = Form(""),
    ddp_eta: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("work_orders")),
):
    """Mark ready for shipment. A DDP order also needs the supplier's dispatch date and the ETA."""
    order = _get_order(db, order_id)
    try:
        if order.is_ddp and order.status == "in_production":
            dispatch = _date(ddp_dispatch_date, "dispatch date", required=True)
            eta = _date(ddp_eta, "ETA", required=True)
            if eta < dispatch:
                raise OrderError("The ETA can't be before the dispatch date.")
            order.ddp_dispatch_date, order.ddp_eta = dispatch, eta
        move(order, "ready", user)
    except OrderError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order_id}", status_code=303)
    if order.is_ddp:
        log(order, "change", f"DDP dispatch {order.ddp_dispatch_date:%d %b %Y}, ETA {order.ddp_eta:%d %b %Y}", user)
    db.flush()
    warning = _asana(order, asana.ready_comment(order, _who(user)), user)
    if order.is_ddp:
        message = f"{order.po_number} is ready for shipment. Its delivery destinations count as Transit until each is received."
    else:
        message = f"{order.po_number} is ready for shipment. You can create its shipments."
    _done(request, message, warning)
    return RedirectResponse(f"/orders/{order_id}", status_code=303)


@router.post("/{order_id}/complete")
def mark_completed(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("work_orders"))):
    return _action(request, db, order_id, "complete", user, "{po} is completed.")


@router.post("/{order_id}/cancel")
def cancel_order(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("cancel_orders"))):
    return _action(request, db, order_id, "cancel", user, "{po} is cancelled.")


@router.post("/{order_id}/status")
def change_status(
    order_id: int,
    request: Request,
    status: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("change_order_status")),
):
    """Change status: admins forwards (or to Cancelled), super admins any way. All data is kept."""
    order = _get_order(db, order_id)
    old = order.status
    try:
        check_status_change(user, order, status)
    except OrderError as exc:
        if is_backwards(old, status):
            raise _forbidden() from exc
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    if status == old:
        flash(request, f"{order.po_number} is already {order.status_label.lower()}.")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    set_status(db, order, status, user)
    db.flush()
    warning = _asana(order, asana.status_comment(order, old, _who(user)), user)
    _done(request, f"{order.po_number} moved from {ORDER_STATUSES[old].lower()} to {order.status_label.lower()}.", warning)
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/deliveries/{destination_id}/receive")
def receive_delivery(
    order_id: int,
    destination_id: int,
    request: Request,
    line_id: list[str] = Form([]),
    received: list[str] = Form([]),
    db: Session = Depends(get_db),
    user: User = Depends(require("work_orders")),
):
    """DDP: mark one delivery destination received (units per SKU). Private UK goes into storage."""
    order = _get_order(db, order_id)
    destination = next((d for d in order.ddp_destinations if d.id == destination_id), None)
    if destination is None:
        raise HTTPException(status_code=404, detail="Delivery destination not found")
    try:
        units: dict[int, int] = {}
        for raw_id, raw_units in zip(line_id, received):
            if not raw_id.isdigit():
                raise OrderError("Something went wrong with the form; please reload the page.")
            value = _int(raw_units, "Received units")
            if value is not None:
                units[int(raw_id)] = value
        shortfalls = ddp.receive_destination(db, order, destination, units, user)
    except OrderError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order_id}#deliveries", status_code=303)
    db.flush()
    comment = asana.received_comment(
        f"{order.po_number} (DDP)", destination.destination_label, destination.total_received,
        destination.total_units, shortfalls, _who(user),
    )
    warning = _asana(order, comment, user)
    message = f"{order.po_number}: {destination.destination_label} received."
    if destination.destination == "private_uk":
        message += " The units were added to storage."
    if shortfalls:
        message += " Shortfall: " + "; ".join(shortfalls) + "."
    _done(request, message, warning)
    return RedirectResponse(f"/orders/{order_id}#deliveries", status_code=303)


@router.post("/{order_id}/asana/retry")
def retry_asana(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("work_orders"))):
    """Make the task if there isn't one, send any comments that didn't go, and bring it up to date."""
    order = _get_order(db, order_id)
    made, problem = asana.retry(order)
    if made:
        log(order, "asana", "Asana task created" + (f" ({problem})" if problem else ""), user)
    if not order.asana_task_url:
        flash(request, f"Still no Asana task: {problem}", "error")
    elif problem and order.asana_pending:
        flash(request, problem, "error")
    else:
        flash(request, ("Asana task created." if made else "Asana is up to date.") + (f" {problem}" if problem else ""))
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.get("/{order_id}/agreement")
def download_agreement(order_id: int, db: Session = Depends(get_db)):
    """The purchase agreement as a PDF (orders in production or later)."""
    order = _get_order(db, order_id)
    if order.status not in AGREEMENT_STATUSES:
        raise HTTPException(status_code=404, detail="No agreement until the order is in production")
    return Response(
        agreement.agreement_pdf(order, get_profile(db)),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="Agreement {order.po_number}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{order_id}/delete")
def delete_order(
    order_id: int,
    request: Request,
    confirm: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("delete_orders")),
):
    """Super admins: delete an order at any status, with its shipments, attachments and Asana
    task. Units its shipments (or DDP completion) added to storage are reversed in the ledger."""
    order = _get_order(db, order_id)
    if confirm.strip().upper() != order.po_number.upper():
        flash(request, f"Type {order.po_number} to confirm the delete.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    po_number = order.po_number
    asana_warning = asana.delete_task(order)
    reversed_units = reverse_order_storage(db, order, user)
    shipments = len(order.shipments)
    for shipment in list(order.shipments):
        db.delete(shipment)
    for attachment in order.attachments:
        delete_attachment_file(attachment)
    db.delete(order)
    message = f"Deleted {po_number}"
    if shipments:
        message += f" and its {shipments} shipment{'s' if shipments != 1 else ''}"
    message += "."
    if reversed_units:
        message += f" {sum(reversed_units.values()):,} units were taken back out of storage."
    if asana_warning:
        flash(request, f"{message} {asana_warning}", "error")
    else:
        flash(request, message)
    return RedirectResponse("/orders", status_code=303)


# ---------------------------------------------------------------- attachments


@router.post("/{order_id}/attachments")
def add_attachments(
    order_id: int,
    request: Request,
    attachments: list[UploadFile] = File([]),
    db: Session = Depends(get_db),
    user: User = Depends(require("work_orders")),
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
        _attach(order, checked, user)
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
    user: User = Depends(require("remove_attachments")),
):
    attachment = _get_attachment(db, order_id, attachment_id)
    order = _get_order(db, order_id)
    delete_attachment_file(attachment)
    db.delete(attachment)
    log(order, "attachment", f"Removed {attachment.filename}", user)
    flash(request, f"Removed {attachment.filename}.")
    return RedirectResponse(f"/orders/{order_id}#attachments", status_code=303)
