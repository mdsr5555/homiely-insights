"""Shipments tab: goods from a purchase order on their way to Amazon or the storage unit
(PLAN.md sections 6 and 9).

Everyone can view shipments. Super admins and admins create, edit, change status and mark
them received; the server refuses everyone else.
"""
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, require
from app.db import get_db
from app.models import (
    COURIERS,
    SHIPMENT_DESTINATIONS,
    SHIPMENT_STATUSES,
    TRANSIT_STATUSES,
    TRANSPORT_MODES,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentLine,
    ShipmentTracking,
    Sku,
    Supplier,
    User,
)
from app.services.orders import OrderError, _decimal, _int, plain_number
from app.services.sales import local_today
from app.services.shipments import (
    MANUAL_SHIPMENT_STATUSES,
    SHIPPABLE_ORDER_STATUSES,
    ShipmentError,
    arrival_note,
    check_contents,
    check_dates,
    clean_fba_id,
    default_cartons,
    default_contents,
    default_eta,
    next_shipment_number,
    parse_tracking,
    receive,
    remaining_by_sku,
    set_shipment_status,
    sync_order_shipped,
    tracking_url,
)
from app.templating import flash, templates

router = APIRouter(prefix="/shipments", dependencies=[Depends(current_user)])

FIELDS = (
    "order_id", "forwarder_id", "forwarder_ref", "destination", "cartons", "carton_length",
    "carton_width", "carton_height", "weight_kg", "transport_mode", "vessel", "voyage",
    "dispatch_date", "eta", "courier", "tracking", "fba_shipment_id", "notes",
)
MAX_LENGTHS = {"forwarder_ref": 100, "vessel": 200, "voyage": 100, "notes": 5000}


class ShipmentForm:
    """Everything the shipment form posts. Contents come as two lists: SKU ids and units."""

    def __init__(
        self,
        order_id: str = Form(""),
        forwarder_id: str = Form(""),
        forwarder_ref: str = Form(""),
        destination: str = Form(""),
        cartons: str = Form(""),
        carton_length: str = Form(""),
        carton_width: str = Form(""),
        carton_height: str = Form(""),
        weight_kg: str = Form(""),
        transport_mode: str = Form(""),
        vessel: str = Form(""),
        voyage: str = Form(""),
        dispatch_date: str = Form(""),
        eta: str = Form(""),
        courier: str = Form(""),
        tracking: str = Form(""),
        fba_shipment_id: str = Form(""),
        notes: str = Form(""),
        line_sku: list[str] = Form([]),
        line_units: list[str] = Form([]),
    ):
        self.values = {
            "order_id": order_id, "forwarder_id": forwarder_id, "forwarder_ref": forwarder_ref,
            "destination": destination, "cartons": cartons, "carton_length": carton_length,
            "carton_width": carton_width, "carton_height": carton_height, "weight_kg": weight_kg,
            "transport_mode": transport_mode, "vessel": vessel, "voyage": voyage,
            "dispatch_date": dispatch_date, "eta": eta, "courier": courier, "tracking": tracking,
            "fba_shipment_id": fba_shipment_id, "notes": notes,
        }
        self.units = {
            sku: units for sku, units in zip(line_sku, line_units + [""] * (len(line_sku) - len(line_units)))
        }


# ---------------------------------------------------------------- helpers


def _order_query():
    return select(PurchaseOrder).options(
        selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku),
        selectinload(PurchaseOrder.shipments).selectinload(Shipment.lines),
        selectinload(PurchaseOrder.supplier),
    )


def _shippable_orders(db: Session, include_id: int | None = None) -> list[PurchaseOrder]:
    """Shipped orders that still have units to put on shipments (plus `include_id`)."""
    orders = db.scalars(
        _order_query()
        .where(or_(PurchaseOrder.status.in_(SHIPPABLE_ORDER_STATUSES), PurchaseOrder.id == (include_id or -1)))
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc())
    ).all()
    # DDP orders never get shipments: the supplier delivers.
    return [o for o in orders if o.id == include_id or (not o.is_ddp and sum(remaining_by_sku(o).values()) > 0)]


def _forwarders(db: Session, include_id: int | None = None) -> list[Supplier]:
    return list(
        db.scalars(
            select(Supplier)
            .where(Supplier.type == "forwarder", or_(Supplier.active.is_(True), Supplier.id == (include_id or -1)))
            .order_by(Supplier.name)
        )
    )


def _get_shipment(db: Session, shipment_id: int) -> Shipment:
    shipment = db.scalar(
        select(Shipment)
        .where(Shipment.id == shipment_id)
        .options(
            selectinload(Shipment.lines).selectinload(ShipmentLine.sku),
            selectinload(Shipment.order).selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku),
        )
    )
    if shipment is None:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return shipment


def _date(value: str, label: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ShipmentError(f"The {label} isn't a valid date.") from exc


def _content_rows(order: PurchaseOrder | None, shipment: Shipment | None, units: dict[str, str] | None, destination: str):
    """One row per SKU on the order: what's left to ship and the units on this shipment.

    `defaults` holds the suggested units for each destination, so the form can switch them
    when the destination changes."""
    if order is None:
        return []
    exclude = shipment.id if shipment else None
    remaining = remaining_by_sku(order, exclude)
    defaults = {dest: default_contents(order, dest, exclude) for dest in SHIPMENT_DESTINATIONS}
    current = {line.sku_id: line.units for line in shipment.lines} if shipment else None
    rows, seen = [], set()
    for line in order.lines:
        if line.sku_id in seen:
            continue
        seen.add(line.sku_id)
        if units is not None:
            value = units.get(str(line.sku_id), "")
        elif current is not None:
            value = str(current.get(line.sku_id, 0))
        else:
            value = str(defaults.get(destination, {}).get(line.sku_id, 0))
        rows.append({
            "sku": line.sku,
            "remaining": remaining.get(line.sku_id, 0),
            "defaults": {dest: d.get(line.sku_id, 0) for dest, d in defaults.items()},
            "value": value,
        })
    return rows


def _values_for(shipment: Shipment) -> dict[str, str]:
    def text(value) -> str:
        return plain_number(value) if value is not None else ""

    return {
        "order_id": str(shipment.order_id), "forwarder_id": text(shipment.forwarder_id),
        "forwarder_ref": shipment.forwarder_ref or "", "destination": shipment.destination,
        "cartons": text(shipment.cartons), "carton_length": text(shipment.carton_length_cm),
        "carton_width": text(shipment.carton_width_cm), "carton_height": text(shipment.carton_height_cm),
        "weight_kg": text(shipment.weight_kg), "transport_mode": shipment.transport_mode or "",
        "vessel": shipment.vessel or "", "voyage": shipment.voyage or "",
        "dispatch_date": text(shipment.dispatch_date), "eta": text(shipment.eta),
        "courier": shipment.courier or "", "tracking": "\n".join(t.number for t in shipment.tracking),
        "fba_shipment_id": shipment.fba_shipment_id or "", "notes": shipment.notes or "",
    }


def _form_page(
    request: Request,
    db: Session,
    shipment: Shipment | None,
    values: dict[str, str],
    units: dict[str, str] | None = None,
    error: str | None = None,
):
    if shipment:
        order = shipment.order
    else:
        order_id = int(values["order_id"]) if values.get("order_id", "").isdigit() else None
        order = db.scalar(_order_query().where(PurchaseOrder.id == order_id)) if order_id else None
    destination = values.get("destination") or "amazon_uk"
    forwarder_id = int(values["forwarder_id"]) if values.get("forwarder_id", "").isdigit() else None
    return templates.TemplateResponse(
        request,
        "shipment_form.html",
        {
            "shipment": shipment,
            "v": values,
            "order": order,
            "orders": _shippable_orders(db, order.id if order else None) if not shipment else [order],
            "forwarders": _forwarders(db, forwarder_id),
            "rows": _content_rows(order, shipment, units, destination),
            "destinations": SHIPMENT_DESTINATIONS,
            "modes": TRANSPORT_MODES,
            "couriers": COURIERS,
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _apply(db: Session, shipment: Shipment, form: ShipmentForm, user: User, is_new: bool) -> PurchaseOrder:
    """Check everything first, then write it onto `shipment`. Raises ShipmentError / OrderError."""
    v = form.values
    if is_new:
        order_id = int(v["order_id"]) if v["order_id"].isdigit() else None
        order = db.scalar(_order_query().where(PurchaseOrder.id == order_id)) if order_id else None
        if order is None or order.status not in SHIPPABLE_ORDER_STATUSES or order.is_ddp:
            raise ShipmentError("Choose a shipped order (Mark as shipped on the order first) with units left to ship.")
    else:
        order = shipment.order
    destination = v["destination"]
    if destination not in SHIPMENT_DESTINATIONS:
        raise ShipmentError("Choose a destination.")
    forwarder = None
    if v["forwarder_id"]:
        forwarder = db.get(Supplier, int(v["forwarder_id"])) if v["forwarder_id"].isdigit() else None
        if forwarder is None or forwarder.type != "forwarder":
            raise ShipmentError("Choose a freight forwarder from the list.")
        if not forwarder.active and forwarder.id != shipment.forwarder_id:
            raise ShipmentError(f"{forwarder.name} is deactivated; choose an active forwarder.")
    for name, limit in MAX_LENGTHS.items():
        if len(v[name].strip()) > limit:
            raise ShipmentError(f"The {name.replace('_', ' ')} is too long.")

    locked = shipment.status == "received"  # received contents can't change
    contents: dict[int, int] = {}
    if not locked:
        for sku, text in form.units.items():
            if not sku.isdigit():
                raise ShipmentError("Something went wrong with the contents; please reload the page.")
            units = _int(text, "Units") or 0
            contents[int(sku)] = contents.get(int(sku), 0) + units
        check_contents(order, contents, shipment.id)

    cartons = _int(v["cartons"], "Cartons")
    length = _decimal(v["carton_length"], "Carton length", maximum=10**6)
    width = _decimal(v["carton_width"], "Carton width", maximum=10**6)
    height = _decimal(v["carton_height"], "Carton height", maximum=10**6)
    weight = _decimal(v["weight_kg"], "Weight", maximum=10**8)
    mode = v["transport_mode"] or None
    if mode and mode not in TRANSPORT_MODES:
        raise ShipmentError("Choose a transport mode.")
    courier = v["courier"] or None
    if courier and courier not in COURIERS:
        raise ShipmentError("Choose a courier.")
    dispatch = _date(v["dispatch_date"], "dispatch date")
    eta = _date(v["eta"], "ETA") or default_eta(dispatch)
    check_dates(dispatch, eta)
    tracking = parse_tracking(v["tracking"])
    fba_id = clean_fba_id(v["fba_shipment_id"], destination)

    # All good: write it.
    if is_new:
        shipment.year = (dispatch or local_today()).year
        shipment.seq, shipment.shipment_number = next_shipment_number(db, shipment.year)
        shipment.created_by = user.id
        shipment.order = order
        set_shipment_status(shipment, "booked", user)
    if fba_id != shipment.fba_shipment_id:
        shipment.amazon_status = None  # a different FBA shipment: check it again
        shipment.amazon_checked_at = None
    shipment.forwarder_id = forwarder.id if forwarder else None
    shipment.forwarder_ref = v["forwarder_ref"].strip() or None
    shipment.destination = destination
    shipment.cartons = cartons
    shipment.carton_length_cm, shipment.carton_width_cm, shipment.carton_height_cm = length, width, height
    shipment.weight_kg = weight
    shipment.transport_mode = mode
    shipment.vessel = v["vessel"].strip() or None
    shipment.voyage = v["voyage"].strip() or None
    shipment.dispatch_date = dispatch
    shipment.eta = eta
    shipment.courier = courier
    shipment.fba_shipment_id = fba_id
    shipment.notes = v["notes"].strip() or None
    if not locked:
        shipment.lines.clear()
        position = 0
        for line in order.lines:  # keep the order's SKU order
            units = contents.pop(line.sku_id, 0)
            if units:
                shipment.lines.append(ShipmentLine(position=position, sku_id=line.sku_id, units=units))
                position += 1
    shipment.tracking.clear()
    shipment.tracking.extend(ShipmentTracking(position=i, number=n) for i, n in enumerate(tracking))
    return order


# ---------------------------------------------------------------- list


@router.get("")
def shipments_page(
    request: Request,
    q: str = "",
    destination: str = "",
    status: str = "",
    sku_id: int | None = None,
    open: bool = False,
    db: Session = Depends(get_db),
):
    in_transit_first = case((Shipment.status.in_(TRANSIT_STATUSES), 0), else_=1)
    stmt = (
        select(Shipment)
        .options(
            selectinload(Shipment.lines).selectinload(ShipmentLine.sku),
            selectinload(Shipment.order),
            selectinload(Shipment.tracking),
        )
        .order_by(in_transit_first, Shipment.eta.is_(None), Shipment.eta, Shipment.id.desc())
    )
    if q.strip():
        like = q.strip()
        stmt = stmt.where(
            or_(
                Shipment.shipment_number.icontains(like, autoescape=True),
                Shipment.order.has(PurchaseOrder.po_number.icontains(like, autoescape=True)),
                Shipment.lines.any(ShipmentLine.sku.has(Sku.seller_sku.icontains(like, autoescape=True))),
                Shipment.tracking.any(ShipmentTracking.number.icontains(like, autoescape=True)),
                Shipment.fba_shipment_id.icontains(like, autoescape=True),
            )
        )
    if destination in SHIPMENT_DESTINATIONS:
        stmt = stmt.where(Shipment.destination == destination)
    if status in SHIPMENT_STATUSES:
        stmt = stmt.where(Shipment.status == status)
    sku = db.get(Sku, sku_id) if sku_id else None
    if sku:
        stmt = stmt.where(Shipment.lines.any(ShipmentLine.sku_id == sku.id))
    if open:
        stmt = stmt.where(Shipment.status.in_(TRANSIT_STATUSES))
    shipments = db.scalars(stmt).all()
    today = local_today()
    return templates.TemplateResponse(
        request,
        "shipments.html",
        {
            "shipments": shipments,
            "arrivals": {s.id: arrival_note(s.eta, today) for s in shipments},
            "q": q,
            "destination": destination,
            "status": status,
            "sku": sku,
            "open": open,
            "destinations": SHIPMENT_DESTINATIONS,
            "statuses": SHIPMENT_STATUSES,
        },
    )


# ---------------------------------------------------------------- create / edit


@router.get("/new")
def new_shipment_page(
    request: Request,
    order_id: str = "",
    destination: str = "amazon_uk",
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_shipments")),
):
    values = dict.fromkeys(FIELDS, "")
    today = local_today()
    values.update(
        order_id=order_id,
        destination=destination if destination in SHIPMENT_DESTINATIONS else "amazon_uk",
        dispatch_date=today.isoformat(),
        eta=default_eta(today).isoformat(),
    )
    order = db.scalar(_order_query().where(PurchaseOrder.id == int(order_id))) if order_id.isdigit() else None
    if order is not None:
        cartons = default_cartons(order, default_contents(order, values["destination"]))
        values.update(
            cartons=plain_number(cartons.cartons) if cartons.cartons is not None else "",
            carton_length=plain_number(cartons.length), carton_width=plain_number(cartons.width),
            carton_height=plain_number(cartons.height), weight_kg=plain_number(cartons.weight_kg),
        )
    return _form_page(request, db, None, values)


@router.post("/new")
def create_shipment(
    request: Request,
    form: ShipmentForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_shipments")),
):
    shipment = Shipment()
    try:
        order = _apply(db, shipment, form, user, is_new=True)
    except (ShipmentError, OrderError) as exc:
        return _form_page(request, db, None, form.values, form.units, str(exc))
    db.add(shipment)
    db.flush()
    sync_order_shipped(order)
    flash(request, f"Created {shipment.shipment_number} for {order.po_number}.")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


@router.get("/{shipment_id}/edit")
def edit_shipment_page(
    shipment_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("edit_shipments"))
):
    shipment = _get_shipment(db, shipment_id)
    return _form_page(request, db, shipment, _values_for(shipment))


@router.post("/{shipment_id}/edit")
def edit_shipment(
    shipment_id: int,
    request: Request,
    form: ShipmentForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_shipments")),
):
    shipment = _get_shipment(db, shipment_id)
    if shipment.status == "cancelled":
        flash(request, "Cancelled shipments can't be edited.", "error")
        return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    try:
        order = _apply(db, shipment, form, user, is_new=False)
    except (ShipmentError, OrderError) as exc:
        db.rollback()
        return _form_page(request, db, _get_shipment(db, shipment_id), form.values, form.units, str(exc))
    db.flush()
    sync_order_shipped(order)
    flash(request, f"Saved {shipment.shipment_number}.")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


# ---------------------------------------------------------------- shipment page and actions


@router.get("/{shipment_id}")
def shipment_page(shipment_id: int, request: Request, db: Session = Depends(get_db)):
    shipment = _get_shipment(db, shipment_id)
    return templates.TemplateResponse(
        request,
        "shipment.html",
        {
            "s": shipment,
            "arrival": arrival_note(shipment.eta, local_today()),
            "tracking": [(t.number, tracking_url(shipment.courier, t.number)) for t in shipment.tracking],
            "statuses": {k: v for k, v in SHIPMENT_STATUSES.items() if k in MANUAL_SHIPMENT_STATUSES},
        },
    )


@router.post("/{shipment_id}/status")
def change_shipment_status(
    shipment_id: int,
    request: Request,
    status: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_shipments")),
):
    shipment = _get_shipment(db, shipment_id)
    if shipment.status == "received":
        flash(request, "This shipment has been received, so its status can't change.", "error")
    elif status not in MANUAL_SHIPMENT_STATUSES:
        flash(request, "Choose a status. To finish a shipment, use Mark received.", "error")
    elif set_shipment_status(shipment, status, user):
        db.flush()
        sync_order_shipped(shipment.order)
        flash(request, f"{shipment.shipment_number} is now {shipment.status_label.lower()}.")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


@router.post("/{shipment_id}/receive")
def receive_shipment(
    shipment_id: int,
    request: Request,
    line_id: list[str] = Form([]),
    received: list[str] = Form([]),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_shipments")),
):
    """Mark received: the units that actually arrived, per line. Private UK goes into storage."""
    shipment = _get_shipment(db, shipment_id)
    try:
        units: dict[int, int] = {}
        for raw_id, raw_units in zip(line_id, received):
            if not raw_id.isdigit():
                raise ShipmentError("Something went wrong with the form; please reload the page.")
            value = _int(raw_units, "Received units")
            if value is not None:
                units[int(raw_id)] = value
        shortfalls = receive(db, shipment, units, user)
    except (ShipmentError, OrderError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/shipments/{shipment_id}#receive", status_code=303)
    message = f"{shipment.shipment_number} received."
    if shipment.destination == "private_uk":
        message += " The units were added to storage."
    if shortfalls:
        message += " Shortfall: " + "; ".join(shortfalls) + "."
    flash(request, message, "error" if shortfalls else "ok")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
