"""Shipments tab: goods from a purchase order on their way to Amazon or the storage unit, in
one or more destination legs (PLAN.md sections 6 and 9).

Everyone can view shipments, and everyone can create, edit and receive them. Super admins
and admins can also cancel a shipment; only super admins can delete one. Every Amazon
destination needs its FBA shipment ID to be saved. The order's Asana task hears about each
shipment created, changed or received.
"""
import json
import re
import secrets
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, require
from app.db import get_db
from app.config import get_settings
from app.models import (
    AMAZON_DESTINATIONS,
    COURIERS,
    LEG_STATUSES,
    SHIPMENT_DESTINATIONS as ORDER_DESTINATIONS,
    SHIPMENT_STATUSES,
    TRANSIT_STATUSES,
    TRANSPORT_MODES,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentDraft,
    ShipmentLeg,
    ShipmentLine,
    ShipmentTracking,
    ShipmentAttachment,
    Sku,
    ProductVariant,
    Supplier,
    User,
)
from app.services import agreement, amazon, amazon_reference, asana, dates, documents, freight, freight_agreement, idempotency, packing
from app.services.accounts import can
from app.services.activity import changes, log, shipment_snapshot
from app.services.addresses import address_problem, company_address
from app.services.company import get_profile
from app.services.orders import OrderError, _decimal, _int, money_text, plain_number, web_link
from app.services.sales import local_today
from app.services.shipments import (
    MANUAL_LEG_STATUSES,
    SHIPPABLE_ORDER_STATUSES,
    CartonInput,
    LegInput,
    ShipmentError,
    apply_legs,
    arrival_note,
    booked_to_in_transit,
    cancel_shipment,
    carton_totals,
    check_dates,
    check_legs,
    clean_fba_id,
    default_cartons,
    default_contents,
    default_eta,
    delete_shipment,
    destination_marketplace,
    known_address,
    next_shipment_number,
    parse_tracking,
    is_backwards,
    leg_choices,
    receive_leg,
    storage_automation,
    remaining_by_sku,
    required_fba_id,
    set_leg_status,
    set_shipment_status,
    shipment_choices,
    sync_order_shipped,
    tracking_url,
)
from app.templating import flash, templates

SHIPMENT_DESTINATIONS = {**ORDER_DESTINATIONS, "other": "Other"}
router = APIRouter(prefix="/shipments", dependencies=[Depends(require("shipments.view"))])

# No shipment-level ETA: each destination (leg) has its own, required.
FREIGHT_HEADER = ("pickup_fee_type", "pickup_fee_value", "platform_fee_base", "origin_address", "payment_terms", "freight_terms", "pickup_fee", "platform_fee_type", "platform_fee_value")
PAYMENT_CHOICES = {"before_shipment": "Before Shipment", "against_bl": "Against Copy of Bill of Lading (B/L)", "on_delivery": "On Delivery"}
FREIGHT_LEG = ("amazon_reference_id", "forwarder_id", "shipping_method", "volumetric_divisor", "agreed_chargeable_weight", "rate_per_kg")
HEADER_FIELDS = ("order_id", "forwarder_id", "forwarder_ref", "transport_mode", "vessel", "voyage", "dispatch_date", "notes")
MAX_LENGTHS = {"forwarder_ref": 100, "vessel": 200, "voyage": 100, "notes": 5000}
PAYMENT_FIELDS = ("alibaba_url", "freight_paid", "freight_paid_on")  # optional: kept as they are when not posted
LEG_KEY = re.compile(r"^leg-(\d+)-destination$")
TYPE_FIELDS = ("key", "id", "sku", "length", "width", "height", "weight", "cartons", "upc")
CARTON_FIELDS = ("count", "length", "width", "height", "weight")


async def posted_form(request: Request) -> dict[str, list[str]]:
    """The posted form as {name: [values]} (legs have numbered field names)."""
    form = await request.form()
    return {key: [str(value) for value in form.getlist(key)] for key in form.keys()}


def _one(form: dict[str, list[str]], key: str) -> str:
    values = form.get(key) or [""]
    return values[0].strip() if values[0] else ""


def read_post(form: dict[str, list[str]]) -> tuple[dict[str, str], list[dict]]:
    """Posted header values and legs (raw text, also used to show the form again)."""
    header = {name: _one(form, name) for name in HEADER_FIELDS}
    header["_present"] = set(form)
    header["_refined"] = _one(form, "refined_form")
    header["_payment_choice"] = _one(form, "payment_choice")
    header["_payment_other"] = _one(form, "payment_other")
    header.update({name: _one(form, name) for name in FREIGHT_HEADER if name in form})
    header.update({name: _one(form, name) for name in PAYMENT_FIELDS if name in form})
    if "pickup_required" in form:
        header["pickup_required"] = _one(form, "pickup_required")
        if header["pickup_required"] not in {"yes", "no"} and header["_refined"] != "1":
            header["pickup_required"] = "no"
        if header["pickup_required"] == "no" and header["_refined"] != "1":
            header["pickup_fee"] = "0"
    header["notes"] = (form.get("notes") or [""])[0]
    if "ct-key" in form:  # the packing list (Carton distribution): carton types, units per SKU
        columns = {name: form.get(f"ct-{name}") or [] for name in TYPE_FIELDS}
        header["_packing"] = {
            "types": [{name: (values[n] if n < len(values) else "").strip() for name, values in columns.items()}
                      for n in range(len(columns["key"]))],
            "ship": {key[len("ship-"):]: _one(form, key) for key in form if key.startswith("ship-")},
        }
        # A mixed carton's contents: ctmix-<row key>-sku / -qty, one pair per SKU in it.
        for row in header["_packing"]["types"]:
            skus, qtys = form.get(f"ctmix-{row['key']}-sku") or [], form.get(f"ctmix-{row['key']}-qty") or []
            row["mix"] = [{"sku": skus[n].strip(), "qty": (qtys[n] if n < len(qtys) else "").strip()}
                          for n in range(len(skus)) if skus[n].strip() or (n < len(qtys) and qtys[n].strip())]
    indexes = sorted(int(m.group(1)) for key in form if (m := LEG_KEY.match(key)))
    legs = []
    for i in indexes:
        prefix = f"leg-{i}-"
        units = {
            key[len(prefix) + len("units-"):]: _one(form, key)
            for key in form if key.startswith(prefix + "units-")
        }
        carton_lists = [form.get(f"{prefix}carton-{name}") or [] for name in CARTON_FIELDS]
        count = max((len(values) for values in carton_lists), default=0)
        cartons = [
            {name: (values[n] if n < len(values) else "") for name, values in zip(CARTON_FIELDS, carton_lists)}
            for n in range(count)
        ]
        legs.append({
            "index": i,
            "id": _one(form, prefix + "id"),
            "destination": _one(form, prefix + "destination"),
            "address": (form.get(prefix + "address") or [""])[0].strip(),
            "fc_code": _one(form, prefix + "fc_code").upper(),
            "fba": _one(form, prefix + "fba"),
            "courier": _one(form, prefix + "courier"),
            "eta": _one(form, prefix + "eta"),
            "tracking": (form.get(prefix + "tracking") or [""])[0],
            "tracking_present": prefix + "tracking" in form,
            "weight_manual": _one(form, prefix + "weight_manual"),
            "units": units,
            "cartons": cartons,
            "freight": {name: _one(form, prefix + name) for name in FREIGHT_LEG if prefix + name in form},
        })
        if prefix + "misc_on" in form:  # the destination's miscellaneous charges switch
            # A hidden "no" comes before the checkbox's "yes", so ticked posts both: on if any is yes.
            on = "yes" if "yes" in (value.strip() for value in form[prefix + "misc_on"]) else "no"
            legs[-1]["misc"] = {"on": on, "amount": _one(form, prefix + "misc_amount"),
                                "description": _one(form, prefix + "misc_description")}
        if "_packing" in header:  # its contents: cartons of the packing list's carton types
            kinds, counts = form.get(prefix + "content-type") or [], form.get(prefix + "content-cartons") or []
            legs[-1]["contents"] = [{"type": kinds[n].strip(), "cartons": (counts[n] if n < len(counts) else "").strip()}
                                    for n in range(len(kinds)) if kinds[n].strip() or (n < len(counts) and counts[n].strip())]
    return header, legs


# ---------------------------------------------------------------- helpers


def _order_query():
    return select(PurchaseOrder).options(
        selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku),
        selectinload(PurchaseOrder.shipments).selectinload(Shipment.legs).selectinload(ShipmentLeg.lines),
        selectinload(PurchaseOrder.supplier),
    )


def _shippable_orders(db: Session, include_id: int | None = None) -> list[PurchaseOrder]:
    """Orders ready for shipment that still have units to put on shipments (plus `include_id`)."""
    orders = db.scalars(
        _order_query()
        .where(or_(PurchaseOrder.status.in_(SHIPPABLE_ORDER_STATUSES), PurchaseOrder.id == (include_id or -1)))
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc())
    ).all()
    # DDP orders never get shipments: the supplier delivers.
    return [o for o in orders if o.id == include_id or (not o.is_ddp and sum(remaining_by_sku(o).values()) > 0)]


def _forwarders(db: Session, include_id: int | None = None, include_ids: set[int] = frozenset()) -> list[Supplier]:
    return list(
        db.scalars(
            select(Supplier)
            .where(Supplier.type == "forwarder", or_(Supplier.active.is_(True), Supplier.id.in_({include_id or -1, *include_ids})))
            .order_by(Supplier.name)
        )
    )


def _get_shipment(db: Session, shipment_id: int) -> Shipment:
    shipment = db.scalar(
        select(Shipment)
        .where(Shipment.id == shipment_id)
        .options(
            selectinload(Shipment.legs).selectinload(ShipmentLeg.lines).selectinload(ShipmentLine.sku),
            selectinload(Shipment.order).selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku),
        )
    )
    if shipment is None:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return shipment


def _get_leg(shipment: Shipment, leg_id: int) -> ShipmentLeg:
    for leg in shipment.legs:
        if leg.id == leg_id:
            return leg
    raise HTTPException(status_code=404, detail="Destination not found")


def _date(value: str, label: str, required: bool = False) -> date | None:
    """A DD/MM/YYYY date from the form (services/dates.py)."""
    try:
        return dates.parse(value, label, required=required)
    except dates.DateError as exc:
        raise ShipmentError(str(exc)) from exc


def _carton_rows(groups) -> list[dict[str, str]]:
    return [
        {
            "count": plain_number(g.cartons), "length": plain_number(getattr(g, "length_cm", None) or getattr(g, "length", None)),
            "width": plain_number(getattr(g, "width_cm", None) or getattr(g, "width", None)),
            "height": plain_number(getattr(g, "height_cm", None) or getattr(g, "height", None)),
            "weight": f"{packing.kg(g.weight_kg):.2f}" if g.weight_kg is not None else "",
        }
        for g in groups
    ]


def default_legs(order: PurchaseOrder, db: Session) -> list[dict]:
    """A new shipment: one leg per destination in the planned split (or one Amazon UK leg),
    pre-filled with what's left to ship: each leg only what the legs above it haven't taken
    (and no more than the plan for its destination); Private UK gets our address. Each leg's
    ETA starts at today + the usual transit days."""
    eta = dates.fmt(default_eta(local_today()))
    planned = [d for d in SHIPMENT_DESTINATIONS if any((line.planned_for(d) or 0) > 0 for line in order.lines)]
    remaining = remaining_by_sku(order)
    taken: dict[int, int] = {}
    legs = []
    for i, destination in enumerate(planned or ["amazon_uk"]):
        # A SKU without a plan suggests all that's left: only the first leg gets it.
        contents = {
            sku_id: min(units, remaining.get(sku_id, 0) - taken.get(sku_id, 0))
            for sku_id, units in default_contents(order, destination).items()
        }
        for sku_id, units in contents.items():
            taken[sku_id] = taken.get(sku_id, 0) + units
        legs.append({
            "index": i, "id": "", "destination": destination,
            "address": company_address(get_profile(db)) if destination == "private_uk" else "",
            "fc_code": "", "fba": "", "courier": "", "eta": eta, "tracking": "",
            "units": {str(k): str(v) for k, v in contents.items()},
            "cartons": _carton_rows(default_cartons(order, contents)),
        })
    return legs


def _type_row(key, sku_id, length, width, height, weight, cartons, upc, type_id="", mix=()) -> dict:
    text = lambda v: plain_number(Decimal(v)) if v not in (None, "") else ""  # noqa: E731
    return {"key": key, "id": str(type_id or ""), "sku": "mixed" if mix else str(sku_id or ""), "length": text(length), "width": text(width),
            "height": text(height), "weight": f"{packing.kg(weight):.2f}" if weight not in (None, "") else "",
            "cartons": str(cartons or ""), "upc": "" if mix else str(upc or ""),
            "mix": [{"sku": str(s), "qty": str(n)} for s, n in mix]}


def default_packing(order: PurchaseOrder, legs: list[dict]) -> list[dict]:
    """A new shipment's packing list, from the order lines' packing details: per SKU, full
    cartons of its units per carton, and one more carton for any units left over (same size,
    to check); each destination gets the cartons for its suggested units (any left over go to
    the last destination with that SKU). Fills each leg's "contents"."""
    remaining = remaining_by_sku(order)
    types: list[dict] = []
    by_sku: dict[int, list[dict]] = {}
    seen: set[int] = set()
    for line in order.lines:
        if line.sku_id in seen or not remaining.get(line.sku_id):
            continue
        seen.add(line.sku_id)
        units, upc = remaining[line.sku_id], line.units_per_carton
        size = (line.carton_length_cm, line.carton_width_cm, line.carton_height_cm, line.carton_weight_kg)
        rows = []
        if upc and units // upc:
            rows.append(_type_row(f"n{len(types) + len(rows)}", line.sku_id, *size, units // upc, upc))
        if not upc or units % upc:
            rows.append(_type_row(f"n{len(types) + len(rows)}", line.sku_id, *size, 1 if upc else "", units % upc if upc else ""))
        types += rows
        by_sku[line.sku_id] = rows
    left = {t["key"]: int(t["cartons"] or 0) for t in types}
    last_with: dict[int, dict] = {}
    for leg in legs:
        leg["contents"] = []
        for sku, text in leg.get("units", {}).items():
            need = int(text or 0)
            for t in by_sku.get(int(sku), []):
                upc = int(t["upc"] or 0)
                if not need or not upc:
                    continue
                take = min(left[t["key"]], need // upc)  # whole cartons only
                if take:
                    leg["contents"].append({"type": t["key"], "cartons": str(take)})
                    left[t["key"]] -= take
                    need = max(need - take * upc, 0)
                last_with[int(sku)] = leg
    for t in types:  # whatever's left goes with the last destination that has its SKU
        if left[t["key"]] and int(t["sku"]) in last_with:
            target = last_with[int(t["sku"])]
            existing = next((c for c in target["contents"] if c["type"] == t["key"]), None)
            if existing:
                existing["cartons"] = str(int(existing["cartons"]) + left[t["key"]])
            else:
                target["contents"].append({"type": t["key"], "cartons": str(left[t["key"]])})
            left[t["key"]] = 0
    return types


def packing_for(shipment: Shipment, legs: list[dict]) -> list[dict]:
    """A saved shipment's packing list for the form, and each leg's "contents". One saved
    before the packing list gets one from its cartons (unsaved), or, when that can't be
    told, a carton type per carton size with the units per carton left to fill in."""
    by_leg = {str(leg.id): leg for leg in shipment.legs}
    if shipment.carton_types:
        types = [_type_row(f"t{t.id}", t.sku_id, t.length_cm, t.width_cm, t.height_cm, t.weight_kg, t.cartons, t.units_per_carton, t.id,
                           [(i.sku_id, i.units) for i in t.items]) for t in shipment.carton_types]
        for leg in legs:
            saved = by_leg.get(leg["id"])
            leg["contents"] = [{"type": f"t{c.carton_type_id}", "cartons": str(c.cartons)} for c in (saved.contents if saved else [])]
        return types
    try:
        kinds, allocations = packing.from_legacy(shipment)
        types = [_type_row(t.key, t.sku_id, t.length, t.width, t.height, t.weight_kg, t.cartons, t.units_per_carton) for t in kinds]
        for leg in legs:
            saved = by_leg.get(leg["id"])
            leg["contents"] = [{"type": a.key, "cartons": str(a.cartons)} for a in allocations.get(saved, [])] if saved else []
        return types
    except packing.LegacyError:
        types = []
        for leg in legs:
            saved = by_leg.get(leg["id"])
            leg["contents"] = []
            if saved is None:
                continue
            skus = [line.sku_id for line in saved.lines]
            for group in saved.cartons:
                key = f"n{len(types)}"
                types.append(_type_row(key, skus[0] if len(skus) == 1 else "", group.length_cm, group.width_cm, group.height_cm,
                                       group.weight_kg, group.cartons, ""))
                leg["contents"].append({"type": key, "cartons": str(group.cartons)})
        return types


def _legs_for(shipment: Shipment) -> list[dict]:
    return [
        {
            "index": i, "id": str(leg.id), "destination": leg.destination, "address": leg.address or "",
            "fc_code": leg.fc_code or "", "fba": leg.fba_shipment_id or "", "courier": leg.courier or "",
            "eta": dates.fmt(leg.eta), "tracking": "\n".join(t.number for t in leg.tracking),
            "units": {str(line.sku_id): str(line.units) for line in leg.lines},
            "cartons": _carton_rows(leg.cartons),
            "weight_manual": "yes" if leg.agreed_chargeable_weight is not None else "no",
            "misc": {"on": "yes" if leg.misc_amount is not None else "no", "amount": money_text(leg.misc_amount),
                     "description": leg.misc_description or ""},
            "chargeable_basis": leg.chargeable_basis or "carton",
            "freight": {name: (money_text(getattr(leg, name)) if name == "rate_per_kg" else str(getattr(leg, name))) if getattr(leg, name) is not None else "" for name in FREIGHT_LEG},
            "received": leg.status == "received", "leg": leg,
        }
        for i, leg in enumerate(shipment.legs)
    ]


def _values_for(shipment: Shipment) -> dict[str, str]:
    def text(value) -> str:
        return plain_number(value) if value is not None else ""

    return {
        **{name: str(getattr(shipment, name) or "") for name in FREIGHT_HEADER},
        "pickup_required": "yes" if shipment.pickup_required or (shipment.pickup_required is None and shipment.origin_address) else "no",
        "pickup_fee_type": shipment.pickup_fee_type or "fixed",
        "pickup_fee_value": money_text(shipment.pickup_fee_value if shipment.pickup_fee_value is not None else shipment.pickup_fee or Decimal("0")),
        "platform_fee_value": money_text(shipment.platform_fee_value),
        "platform_fee_base": shipment.platform_fee_base or "freight_pickup",
        "order_id": str(shipment.order_id), "forwarder_id": text(shipment.forwarder_id),
        "forwarder_ref": shipment.forwarder_ref or "", "transport_mode": shipment.transport_mode or "",
        "vessel": shipment.vessel or "", "voyage": shipment.voyage or "",
        "dispatch_date": dates.fmt(shipment.dispatch_date), "notes": shipment.notes or "",
        "alibaba_url": shipment.alibaba_url or "", "freight_paid": "yes" if shipment.freight_paid else "no",
        "freight_paid_on": dates.fmt(shipment.freight_paid_on),
    }


def _sku_rows(order: PurchaseOrder | None, shipment: Shipment | None) -> list[dict]:
    """The order's SKUs with what's left to ship (not counting this shipment) and each
    destination's suggestion, for the contents of every leg."""
    if order is None:
        return []
    exclude = shipment.id if shipment else None
    remaining = remaining_by_sku(order, exclude)
    defaults = {dest: default_contents(order, dest, exclude) for dest in SHIPMENT_DESTINATIONS}
    rows, seen = [], set()
    for line in order.lines:
        if line.sku_id in seen:
            continue
        seen.add(line.sku_id)
        rows.append({
            "sku": line.sku,
            "remaining": remaining.get(line.sku_id, 0),
            "defaults": {dest: d.get(line.sku_id, 0) for dest, d in defaults.items()},
        })
    return rows


def _supplier_address(order: PurchaseOrder | None) -> str:
    supplier = order.supplier if order else None
    if supplier is None:
        return ""
    return "\n".join(x.strip() for x in [supplier.company or supplier.name, supplier.address or "", supplier.city or "", supplier.country or ""] if x and x.strip())


def pickup_suggestion(order):
    if order and order.incoterm == "EXW" and order.free_delivery_to_forwarder is not None:
        return "no" if order.free_delivery_to_forwarder else "yes"
    if order and order.incoterm == "FOB":
        return "no"
    return ""


def _form_page(
    request: Request,
    db: Session,
    shipment: Shipment | None,
    values: dict[str, str],
    legs: list[dict],
    error: str | None = None,
):
    if shipment:
        order = shipment.order
    else:
        order_id = int(values["order_id"]) if values.get("order_id", "").isdigit() else None
        order = db.scalar(_order_query().where(PurchaseOrder.id == order_id)) if order_id else None
    forwarder_id = int(values["forwarder_id"]) if values.get("forwarder_id", "").isdigit() else None
    if shipment:  # received legs are shown but can't change
        received = {leg["id"]: leg for leg in _legs_for(shipment) if leg["received"]}
        for raw in legs:
            if raw.get("id") in received and "freight" in raw:
                received[raw["id"]]["freight"].update(raw["freight"])
                received[raw["id"]]["weight_manual"] = raw.get("weight_manual", "no")
        legs = [leg for leg in legs if leg.get("id") not in received] + list(received.values())
    # The packing list (Carton distribution): as posted, as saved, or suggested from the order.
    posted = values.get("_packing")
    if posted:
        carton_types = [row for row in posted["types"] if any(v for k, v in row.items() if k not in ("key", "id"))]
        ship_units = {k: v for k, v in posted["ship"].items()}
    elif shipment:
        carton_types = packing_for(shipment, legs)
        ship_units = {}
        for line in shipment.lines:
            ship_units[str(line.sku_id)] = str(int(ship_units.get(str(line.sku_id), 0)) + line.units)
    else:
        carton_types = default_packing(order, legs) if order else []
        ship_units = {str(k): str(v) for k, v in remaining_by_sku(order).items()} if order else {}
    if shipment:
        saved = {str(leg.id): leg for leg in shipment.legs}
        for leg in legs:
            if leg.get("received") and leg["id"] in saved:
                leg["contents"] = [{"type": f"t{c.carton_type_id}", "cartons": str(c.cartons)} for c in saved[leg["id"]].contents]
    names = {line.sku_id: line.sku for line in order.lines} if order else {}
    return templates.TemplateResponse(
        request,
        "shipment_form.html",
        {
            "shipment": shipment,
            "forwarder_required": shipment is None or shipment.forwarder_id is not None,
            "v": values,
            "order": order,
            "orders": _shippable_orders(db, order.id if order else None) if not shipment else [order],
            "forwarders": _forwarders(db, forwarder_id, {leg.forwarder_id for leg in shipment.legs if leg.forwarder_id} if shipment else set()),
            "legs": legs,
            "sku_rows": _sku_rows(order, shipment),
            "carton_types": carton_types,
            "ship_units": ship_units,
            "type_skus": names,
            "default_leg_eta": dates.fmt(default_eta(local_today())),
            "company_address": company_address(get_profile(db)),
            "destinations": SHIPMENT_DESTINATIONS,
            "amazon_destinations": AMAZON_DESTINATIONS,
            "modes": TRANSPORT_MODES,
            "shipping_methods": freight.METHODS,
            "divisors": freight.divisors(),
            "forwarder_divisors": {str(f.id): f.divisor_overrides for f in db.scalars(select(Supplier).where(
                Supplier.type == "forwarder", Supplier.volumetric_divisors.is_not(None)))},
            # Pickup / collection address suggestion: the order's supplier (editable).
            "supplier_address": _supplier_address(order),
            "pickup_suggestion": pickup_suggestion(order) if not shipment else "",
            "payment_choices": {"before_shipment": "Before Shipment", "against_bl": "Against Copy of Bill of Lading (B/L)", "on_delivery": "On Delivery", "other": "Other"},
            "payment_choice": values.get("_payment_choice") or next((key for key, text in PAYMENT_CHOICES.items() if text == values.get("payment_terms")), "other" if values.get("payment_terms") else "before_shipment"),
            "couriers": COURIERS,
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _parse_leg(raw: dict, n: int, dispatch: date | None, sku_ids: set[int]) -> LegInput:
    destination = raw["destination"]
    if destination not in SHIPMENT_DESTINATIONS:
        raise ShipmentError(f"Destination {n}: choose Amazon UK, Amazon FR, Private UK or Other.")
    label = f"Destination {n} ({SHIPMENT_DESTINATIONS[destination]})"
    address = raw["address"] or None
    # Private UK needs our address; Amazon warehouses can be filled in once known.
    if destination == "other" and not address:
        raise ShipmentError(f"{label}: enter the delivery address.")
    if destination == "private_uk" or address:
        problem = address_problem(address, destination)
        if problem:
            raise ShipmentError(f"{label}: {problem}")
    courier = raw["courier"] or None
    if courier and courier not in COURIERS:
        raise ShipmentError(f"{label}: choose a courier.")
    if not (raw["eta"] or "").strip():
        raise ShipmentError(f"{label}: enter its ETA ({dates.HINT}).")
    eta = _date(raw["eta"], f"{label} ETA")
    check_dates(dispatch, eta, f"{label}: the ETA")
    contents: dict[int, int] = {}
    cartons = []
    if "contents" in raw:  # the packing list fills these in (_packing)
        raw = {**raw, "units": {}, "cartons": []}
    for sku, text in raw["units"].items():
        if not sku.isdigit() or int(sku) not in sku_ids:
            raise ShipmentError("Something went wrong with the contents; please reload the page.")
        contents[int(sku)] = _int(text, f"{label}: units") or 0
    for row in raw["cartons"]:
        if not any(row.values()):
            continue
        count = _int(row["count"], f"{label}: number of cartons", minimum=1)
        if count is None:
            raise ShipmentError(f"{label}: enter the number of cartons for each carton size.")
        cartons.append(CartonInput(
            cartons=count,
            length=_decimal(row["length"], f"{label}: carton length", maximum=10**6),
            width=_decimal(row["width"], f"{label}: carton width", maximum=10**6),
            height=_decimal(row["height"], f"{label}: carton height", maximum=10**6),
            weight_kg=_decimal(row["weight"], f"{label}: carton weight", maximum=10**5),
        ))
        if cartons[-1].weight_kg is not None:
            cartons[-1].weight_kg = packing.kg(cartons[-1].weight_kg)  # weights round to 2 decimals
        for name in ("length", "width", "height"):
            value = getattr(cartons[-1], name)
            if value is not None and value != value.quantize(Decimal("0.1")):
                raise ShipmentError(f"{label}: use one decimal place for dimensions.")
    fc_code = (raw["fc_code"] or "")[:10] or None
    return LegInput(
        destination=destination,
        address=address,
        fc_code=fc_code if destination in AMAZON_DESTINATIONS else None,
        fba_shipment_id=required_fba_id(raw["fba"], destination, label),
        courier=courier,
        eta=eta,
        tracking=parse_tracking(raw["tracking"]) if raw.get("tracking_present", True) else None,
        contents=contents,
        cartons=cartons,
        leg_id=int(raw["id"]) if raw["id"].isdigit() else None,
    )


def _packing(raw: dict, raw_legs: list[dict], order: PurchaseOrder, shipment: Shipment, received: dict) -> "packing.Packing":
    """The posted packing list, checked (packing.check). Raises ShipmentError."""
    sku_ids = {line.sku_id for line in order.lines}
    names = {line.sku_id: line.display_sku for line in order.lines}
    saved_ids = {t.id for t in shipment.carton_types if t.id is not None}
    # Each posted row's own key, before a saved type's becomes "t<id>" (so destinations follow it).
    posted_keys = [row["key"] for row in raw["types"]
                   if any(v for k, v in row.items() if k not in ("key", "id", "mix")) or row.get("mix")]
    try:
        types = packing.parse_types(raw["types"], saved_ids)
    except packing.PackingError as exc:
        raise ShipmentError(str(exc)) from exc
    for t, key in zip(types, posted_keys):
        t.key = key or t.key
    ship = {}
    for sku, text in raw["ship"].items():
        if not sku.isdigit() or int(sku) not in sku_ids:
            raise ShipmentError("Something went wrong with the units per SKU; please reload the page.")
        ship[int(sku)] = _int(text, f"{names[int(sku)]}: units in this shipment") or 0
    legs = []
    for n, raw_leg in enumerate(raw_legs, 1):
        legs.append([packing.Allocation(c["type"], _int(c["cartons"], f"Destination {n}: number of cartons") or 0)
                     for c in raw_leg.get("contents", [])])
    plan = packing.Packing(types, ship, legs)
    fixed: dict[str, int] = {}
    locked: dict[str, tuple] = {}
    for leg in received.values():
        for c in leg.contents:
            key = f"t{c.carton_type_id}"
            fixed[key] = fixed.get(key, 0) + c.cartons
            locked[key] = packing._shape(c.carton_type)
    for t in types:  # a saved type keeps its key ("t<id>") so received destinations still find it
        if t.type_id:
            old_key, t.key = t.key, f"t{t.type_id}"
            for contents in legs:
                for a in contents:
                    if a.key == old_key:
                        a.key = t.key
    try:
        packing.check(plan, names, sku_ids, fixed, locked)
    except packing.PackingError as exc:
        raise ShipmentError(str(exc)) from exc
    return plan


def _apply(db: Session, shipment: Shipment, header: dict[str, str], raw_legs: list[dict], user: User, is_new: bool) -> PurchaseOrder:
    """Check everything first, then write it onto `shipment`. Raises ShipmentError / OrderError."""
    if is_new:
        order_id = int(header["order_id"]) if header["order_id"].isdigit() else None
        order = db.scalar(_order_query().where(PurchaseOrder.id == order_id)) if order_id else None
        if order is None or order.status not in SHIPPABLE_ORDER_STATUSES or order.is_ddp:
            raise ShipmentError("Choose an order that's ready for shipment (Mark ready for shipment on the order first) with units left to ship.")
    else:
        order = shipment.order
    if not header["forwarder_id"] and (is_new or shipment.forwarder_id is not None):
        raise ShipmentError("Please select a freight forwarder.")
    forwarder = None
    if header["forwarder_id"]:
        forwarder = db.get(Supplier, int(header["forwarder_id"])) if header["forwarder_id"].isdigit() else None
        if forwarder is None or forwarder.type != "forwarder":
            raise ShipmentError("Choose a freight forwarder from the list.")
        if not forwarder.active and forwarder.id != shipment.forwarder_id:
            raise ShipmentError(f"{forwarder.name} is deactivated; choose an active forwarder.")
    for name, limit in MAX_LENGTHS.items():
        if len(header[name].strip()) > limit:
            raise ShipmentError(f"The {name.replace('_', ' ')} is too long.")
    mode = header["transport_mode"] or None
    if mode and mode not in TRANSPORT_MODES:
        raise ShipmentError("Choose a transport mode.")
    dispatch = _date(header["dispatch_date"], "dispatch date")
    # Not dispatched before the order was ready for shipment (super admins may: logged below).
    early_dispatch = bool(dispatch and order.ready_at and dispatch < dates.local_date(order.ready_at))
    if early_dispatch and not can(user, "shipments.dispatch_before_ready"):
        raise ShipmentError(
            f"The dispatch date can't be before {dates.fmt(order.ready_at)}, when {order.po_number} "
            "was marked ready for shipment."
        )

    received = {leg.id: leg for leg in shipment.legs if leg.status == "received"}
    sku_ids = {line.sku_id for line in order.lines}
    legs = [
        _parse_leg(raw, n, dispatch, sku_ids)
        for n, raw in enumerate(raw_legs, 1)
        if not (raw["id"].isdigit() and int(raw["id"]) in received)
    ]
    locked: dict[int, int] = {}
    for leg in received.values():
        for line in leg.lines:
            locked[line.sku_id] = locked.get(line.sku_id, 0) + line.units
    plan = None
    if "_packing" in header:
        plan = _packing(header["_packing"], [raw for raw in raw_legs if not (raw["id"].isdigit() and int(raw["id"]) in received)],
                        order, shipment, received)
        for leg_input, contents in zip(legs, plan.legs):
            leg_input.contents, leg_input.cartons = packing.destination(plan, contents)
    check_legs(order, legs, shipment.id, locked)

    refined = header.get("_refined") == "1"
    if refined:
        if header.get("pickup_required") not in {"yes", "no"}:
            raise ShipmentError("Choose whether pickup is required.")
        pickup_required = header["pickup_required"] == "yes"
        if pickup_required and not header.get("origin_address", "").strip():
            raise ShipmentError("Collection Address is required when pickup is selected.")
        if pickup_required and not header.get("pickup_fee_value", "").strip():
            raise ShipmentError("Enter the pickup fee (0 if there's no charge) when pickup is selected.")
        if not pickup_required:
            # No pickup: no collection address and no pickup fee, in totals or the agreement.
            header["origin_address"] = ""
            header["pickup_fee_value"], header["pickup_fee_type"] = "0", "fixed"
        choice = header.get("_payment_choice")
        if choice == "other":
            if not header.get("_payment_other", "").strip():
                raise ShipmentError("Enter the custom payment terms.")
            header["payment_terms"] = header["_payment_other"].strip()
        elif choice in PAYMENT_CHOICES:
            header["payment_terms"] = PAYMENT_CHOICES[choice]
        else:
            raise ShipmentError("Choose agreed payment terms.")
    if not is_new and "notes" not in header.get("_present", ()):
        header["notes"] = shipment.notes or ""
    header_costs = {}
    for name in FREIGHT_HEADER:
        if name not in header:
            continue
        value = header[name]
        if name in {"pickup_fee", "pickup_fee_value", "platform_fee_value"}:
            number = _decimal(value, name.replace("_", " "))
            if name in {"platform_fee_value", "pickup_fee_value"} and number is not None:
                number = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)  # USD or %, to 2 decimals
            value = freight.money(number) if name == "pickup_fee" and number is not None else number
        elif name == "pickup_fee_type":
            value = value or "fixed"
            if value not in {"fixed", "percent"}:
                raise ShipmentError("Choose USD or % for the pickup fee.")
        elif name == "platform_fee_base":
            value = value or "freight"
            if value not in {"freight", "freight_pickup"}:
                raise ShipmentError("Choose a valid platform fee basis.")
        elif name == "platform_fee_type":
            value = value or "none"
            if value not in {"none", "fixed", "percent"}:
                raise ShipmentError("Choose a platform fee type.")
        else:
            if len(value) > 10000:
                raise ShipmentError("The freight agreement text is too long.")
            value = value or None
        header_costs[name] = value
    fee_type = header_costs.get("platform_fee_type", shipment.platform_fee_type)
    fee_value = header_costs.get("platform_fee_value", shipment.platform_fee_value)
    if fee_type == "percent" and fee_value is not None and fee_value > 100:
        raise ShipmentError("The platform fee percentage cannot exceed 100.")
    if header_costs.get("pickup_fee_type") == "percent" and (header_costs.get("pickup_fee_value") or 0) > 100:
        raise ShipmentError("The pickup fee percentage cannot exceed 100.")
    leg_costs = []
    existing = {str(leg.id): leg for leg in shipment.legs}
    for raw in raw_legs:
        values = {}
        for name, value in raw.get("freight", {}).items():
            if name in {"rate_per_kg", "agreed_chargeable_weight", "volumetric_divisor"}:
                value = _decimal(value, name.replace("_", " "))
                if name == "volumetric_divisor" and value == 0:
                    raise ShipmentError("The volumetric divisor must be above zero.")
                if value is not None:
                    value = value.quantize(Decimal("0.001" if name == "volumetric_divisor" else "0.01"), rounding=ROUND_HALF_UP)  # rates and weights: 2 decimals
                    if name == "volumetric_divisor" and value == 0:
                        raise ShipmentError("The volumetric divisor must be at least 0.001.")
            elif name == "shipping_method":
                value = value or None
                if value and value not in freight.METHODS:
                    raise ShipmentError("Choose a shipping method.")
            elif name == "forwarder_id":
                candidate = db.get(Supplier, int(value)) if value.isdigit() else None
                old = existing.get(raw["id"])
                if value and (candidate is None or candidate.type != "forwarder" or (not candidate.active and (not old or old.forwarder_id != candidate.id))):
                    raise ShipmentError("Choose an active freight forwarder for the destination.")
                value = candidate.id if candidate else None
            else:
                if len(value) > 1024:
                    raise ShipmentError("The Amazon reference ID is too long.")
                value = value or None
            values[name] = value
        if refined:
            if raw.get("weight_manual") != "yes":
                values["agreed_chargeable_weight"] = None
            old_leg = existing.get(raw["id"])
            if old_leg is None:
                values["chargeable_basis"] = "total"
            selected_method = values.get("shipping_method", old_leg.shipping_method if old_leg else None)
            mode_for_leg = selected_method or mode
            old_method = (old_leg.shipping_method or shipment.transport_mode) if old_leg else None
            # The divisor is the server's, never the browser's: it follows the destination's
            # own method (freight.divisors()). A saved destination whose method hasn't changed
            # keeps its divisor, so editing an older shipment never changes its cost by itself.
            values.pop("volumetric_divisor", None)
            if old_leg is None or mode_for_leg != old_method or old_leg.volumetric_divisor is None:
                leg_forwarder = db.get(Supplier, values["forwarder_id"]) if values.get("forwarder_id") else forwarder
                values["volumetric_divisor"] = freight.divisor_for(mode_for_leg, leg_forwarder)
        old_leg = existing.get(raw["id"])
        if old_leg and any(t.carton_number is not None for t in old_leg.tracking) and old_leg.status != "received":
            old_sizes = [(c.cartons, c.length_cm, c.width_cm, c.height_cm) for c in old_leg.cartons]
            parsed_leg = next((leg for leg in legs if leg.leg_id == old_leg.id), None)
            if parsed_leg and old_sizes != [(c.cartons, c.length, c.width, c.height) for c in parsed_leg.cartons]:
                raise ShipmentError("Remove the assigned carton tracking numbers before changing carton counts or sizes.")
        misc = raw.get("misc")
        if misc is not None:  # Miscellaneous charges: on with an amount and what it's for, or off
            where = f"Destination {raw_legs.index(raw) + 1}"
            if misc["on"] == "yes":
                amount = _decimal(misc["amount"], f"{where}: miscellaneous charges")
                if amount is None or amount <= 0:
                    raise ShipmentError(f"{where}: enter the miscellaneous charges amount (USD), or switch them off.")
                description = " ".join(misc["description"].split())
                if not description:
                    raise ShipmentError(f"{where}: say what the miscellaneous charges are for (e.g. Amazon FR handling fee).")
                if len(description) > 200:
                    raise ShipmentError(f"{where}: the miscellaneous charges description is too long (200 characters at most).")
                values["misc_amount"], values["misc_description"] = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), description
            else:
                values["misc_amount"], values["misc_description"] = None, None
        leg_costs.append((raw, values))

    alibaba_url = web_link(header["alibaba_url"]) if "alibaba_url" in header else shipment.alibaba_url
    paid = (header.get("freight_paid") == "yes") if "freight_paid" in header else bool(shipment.freight_paid)
    paid_on = None
    paid_override = None  # why a super admin's date was allowed (logged below)
    if paid:
        paid_on = (_date(header.get("freight_paid_on", ""), "freight paid on") if "freight_paid_on" in header
                   else shipment.freight_paid_on)
        if paid_on is None:
            raise ShipmentError("Freight paid on: enter the date the freight was paid (DD/MM/YYYY).")
        created = shipment.created_at.date() if shipment.created_at else local_today()
        early = []
        if paid_on < created:
            early.append(f"the shipment was created ({dates.fmt(created)})")
        if order.order_date and paid_on < order.order_date:
            early.append(f"the order date ({dates.fmt(order.order_date)})")
        any_past_date = can(user, "shipments.freight_paid_any_date")
        if paid_on != shipment.freight_paid_on:
            # Super admins may set any past date (e.g. a shipment entered late), but not a future
            # one; everyone else: not before the shipment was created, nor the order date.
            if early and not any_past_date:
                raise ShipmentError(f"Freight paid on can't be before {early[0]}.")
            if any_past_date and paid_on > local_today():
                raise ShipmentError("Freight paid on can't be in the future.")
            if early:
                paid_override = "before " + " and ".join(early)

    # All good: write it.
    dispatch_before = shipment.dispatch_date
    if is_new:
        shipment.year = (dispatch or local_today()).year
        shipment.seq, shipment.shipment_number = next_shipment_number(db, shipment.year)
        shipment.created_by = user.id
        shipment.order = order
        shipment.status = "booked"
    shipment.forwarder_id = forwarder.id if forwarder else None
    shipment.forwarder = forwarder
    shipment.forwarder_ref = header["forwarder_ref"].strip() or None
    shipment.transport_mode = mode
    shipment.vessel = header["vessel"].strip() or None
    shipment.voyage = header["voyage"].strip() or None
    shipment.dispatch_date = dispatch
    shipment.notes = header["notes"].strip() or None
    shipment.alibaba_url = alibaba_url
    shipment.freight_paid, shipment.freight_paid_on = paid, paid_on
    if early_dispatch and dispatch != dispatch_before:
        log(order, "shipment", f"{shipment.shipment_number}: dispatch date {dates.fmt(dispatch)}, before "
                               f"{order.po_number} was marked ready for shipment ({dates.fmt(order.ready_at)}): super admin override",
            user, shipment=shipment)
    if paid_override:
        log(order, "shipment", f"{shipment.shipment_number}: freight paid on {dates.fmt(paid_on)}, {paid_override}: "
                               "super admin override", user, shipment=shipment)
    written = apply_legs(shipment, order, legs)
    if plan is not None:
        packing.save(shipment, plan, written)
    else:  # posted without a packing list (older forms): one from the cartons when it can be told
        for leg in shipment.legs:
            leg.contents.clear()
        shipment.carton_types.clear()
        packing.convert(shipment)
    for name, value in header_costs.items():
        setattr(shipment, name, value)
    unreceived = iter(sorted((leg for leg in shipment.legs if leg.status != "received"), key=lambda leg: leg.position))
    for raw, values in leg_costs:
        leg = existing.get(raw["id"])
        if leg is None or leg.status != "received":
            leg = next(unreceived)
        for name, value in values.items():
            setattr(leg, name, value)
        if leg.destination not in AMAZON_DESTINATIONS:
            leg.amazon_reference_id = None
        leg.shipping_cost = freight.leg_cost(leg).cost
    if refined:
        shipment.pickup_required = pickup_required
    if shipment.pickup_fee_value is not None:
        shipment.pickup_fee = freight.summary(shipment)["pickup"]
    # The shipment's own ETA is its earliest destination's (used for sorting and the lists).
    shipment.eta = min((leg.eta for leg in shipment.legs if leg.eta), default=None)
    return order


def _asana(order: PurchaseOrder, comment: str | None, user: User) -> str | None:
    """Tell the order's Asana task (never blocks: a failure is logged and kept for Retry Asana)."""
    warning = asana.update(order, comment)
    if warning:
        log(order, "asana", warning, user)
    return warning


def _done(request: Request, message: str, warning: str | None) -> None:
    flash(request, f"{message} {warning}" if warning else message, "error" if warning else "ok")


def _saved(request: Request, control: str, warning: str | None) -> None:
    """A status dropdown saved: "Saved" shows next to it (`control`: "shipment" or "leg-<id>");
    the top of the page only says something when Asana wasn't updated."""
    request.session["saved_status"] = control
    if warning:
        flash(request, warning, "error")


def _transit_prompt(request: Request, shipment: Shipment, paid_before: date | None) -> None:
    """Freight paid on was just entered (or changed) and a destination is still Booked: the
    shipment page asks whether to move them to In transit."""
    if shipment.freight_paid_on and shipment.freight_paid_on != paid_before and any(leg.status == "booked" for leg in shipment.legs):
        request.session["transit_prompt"] = shipment.id
    # And its order is still Ready for shipment: ask whether to mark it Completed (skipped, the
    # bell reminds managers 3 days after the freight paid date, then weekly: services/notifications.py).
    if shipment.freight_paid_on and shipment.freight_paid_on != paid_before and shipment.order.status == "ready_for_shipment":
        request.session["freight_complete_prompt"] = shipment.id


# ---------------------------------------------------------------- list


@router.get("")
def shipments_page(
    request: Request,
    q: str = "",
    destination: str = "",
    status: str = "",
    sku_id: int | None = None,
    master_product_id: int | None = None,
    open: bool = False,
    db: Session = Depends(get_db),
):
    # By status (Booked -> In transit -> Delivered -> Received, Cancelled last), newest first in each.
    by_status = case({s: i for i, s in enumerate(LEG_STATUSES)}, value=Shipment.status, else_=len(LEG_STATUSES))
    stmt = (
        select(Shipment)
        .options(
            selectinload(Shipment.legs).selectinload(ShipmentLeg.lines).selectinload(ShipmentLine.sku),
            selectinload(Shipment.legs).selectinload(ShipmentLeg.tracking),
            selectinload(Shipment.legs).selectinload(ShipmentLeg.cartons),
            selectinload(Shipment.order),
        )
        .order_by(by_status, Shipment.id.desc())
    )
    if q.strip():
        like = q.strip()
        stmt = stmt.where(
            or_(
                Shipment.shipment_number.icontains(like, autoescape=True),
                Shipment.order.has(PurchaseOrder.po_number.icontains(like, autoescape=True)),
                Shipment.legs.any(ShipmentLeg.lines.any(ShipmentLine.sku.has(or_(Sku.seller_sku.icontains(like, autoescape=True),Sku.master_product.has(ProductVariant.master_sku.icontains(like,autoescape=True)))))),
                Shipment.legs.any(ShipmentLeg.tracking.any(ShipmentTracking.number.icontains(like, autoescape=True))),
                Shipment.legs.any(ShipmentLeg.fba_shipment_id.icontains(like, autoescape=True)),
            )
        )
    if destination in SHIPMENT_DESTINATIONS:
        stmt = stmt.where(Shipment.legs.any(ShipmentLeg.destination == destination))
    if status in SHIPMENT_STATUSES:
        stmt = stmt.where(Shipment.status == status)
    sku = db.get(Sku, sku_id) if sku_id else None
    if sku:
        stmt = stmt.where(Shipment.legs.any(ShipmentLeg.lines.any(ShipmentLine.sku_id == sku.id)))
    if master_product_id is not None:
        stmt=stmt.where(Shipment.legs.any(ShipmentLeg.lines.any(or_(ShipmentLine.master_variant_id==master_product_id,ShipmentLine.master_variant_id.is_(None)&ShipmentLine.sku.has(Sku.master_variant_id==master_product_id)))))
    if open:
        stmt = stmt.where(
            Shipment.status != "cancelled", Shipment.legs.any(ShipmentLeg.status.in_(TRANSIT_STATUSES))
        )
    shipments = db.scalars(stmt).all() if status != "draft" else []
    # Drafts (Save for later): listed first with a Draft badge; they count nowhere.
    drafts = []
    if status in ("", "draft") and not sku and master_product_id is None and not open and not destination:
        drafts = db.scalars(select(ShipmentDraft).options(selectinload(ShipmentDraft.order)).order_by(ShipmentDraft.updated_at.desc(), ShipmentDraft.id.desc())).all()
        if q.strip():
            drafts = [d for d in drafts if d.order and q.strip().casefold() in d.order.po_number.casefold()]
    today = local_today()
    return templates.TemplateResponse(
        request,
        "shipments.html",
        {
            "shipments": shipments,
            "drafts": drafts,
            "arrivals": {s.id: arrival_note(s.eta, today) for s in shipments},
            "q": q,
            "destination": destination,
            "status": status,
            "sku": sku,
            "open": open,
            "destinations": SHIPMENT_DESTINATIONS,
            "statuses": {**SHIPMENT_STATUSES, "draft": "Draft"},
        },
    )


# ---------------------------------------------------------------- create / edit


@router.get("/new")
def new_shipment_page(
    request: Request,
    order_id: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.create")),
):
    values = dict.fromkeys(HEADER_FIELDS, "")
    today = local_today()
    values.update(order_id=order_id, dispatch_date=dates.fmt(today), transport_mode="sea", pickup_required="", platform_fee_base="freight")
    order = db.scalar(_order_query().where(PurchaseOrder.id == int(order_id))) if order_id.isdigit() else None
    values["pickup_required"] = pickup_suggestion(order)
    values["alibaba_url"] = (order.alibaba_url or "") if order else ""  # pre-filled from the order's link
    values["freight_paid"] = "no"
    return _form_page(request, db, None, values, default_legs(order, db) if order else [])


@router.post("/new")
def create_shipment(
    request: Request,
    form: dict = Depends(posted_form),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.create")),
):
    header, raw_legs = read_post(form)
    header["draft_id"] = _one(form, "draft_id")  # a draft being finished (removed once created)
    token = _one(form, "form_token")
    if _one(form, "_action") == "draft":  # Save for later: kept as posted, nothing checked or counted
        if (again := idempotency.claim(db, token, user, "shipment:draft")) is not None:
            flash(request, idempotency.REPEAT_MESSAGE)
            return RedirectResponse(again, status_code=303)
        return _save_draft(request, db, form, header, raw_legs, token, user)
    if (again := idempotency.claim(db, token, user, "shipment:new")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    shipment = Shipment()
    try:
        order = _apply(db, shipment, header, raw_legs, user, is_new=True)
    except (ShipmentError, OrderError) as exc:
        db.rollback()
        return _form_page(request, db, None, header, raw_legs, str(exc))
    db.add(shipment)
    db.flush()
    if header["draft_id"].isdigit() and (draft := db.get(ShipmentDraft, int(header["draft_id"]))) is not None:
        db.delete(draft)  # created for real: the draft has done its job
    sync_order_shipped(order)
    legs = ", ".join(f"{leg.destination_label} ({leg.total_units:,} units)" for leg in shipment.legs)
    log(order, "shipment", f"Shipment {shipment.shipment_number} created: {legs}", user, shipment=shipment)
    warning = _asana(order, asana.shipment_comment(shipment, user.name or user.email, created=True), user)
    message = f"Created {shipment.shipment_number} for {order.po_number}."
    if order.status == "ready_for_shipment":
        if order.remaining_units == 0:
            request.session["complete_prompt"] = order.id
        else:
            message += f" {order.remaining_units:,} units still to ship."
    _transit_prompt(request, shipment, None)
    _done(request, message, warning)
    idempotency.done(db, token, f"/shipments/{shipment.id}")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


# ---------------------------------------------------------------- drafts (Save for later)

MAX_DRAFT = 500_000  # characters of saved form


def _save_draft(request, db, form, header, raw_legs, token, user):
    """The new shipment form saved as it is (incomplete fields allowed): a ShipmentDraft, which
    counts nowhere. Opened again from the Shipments list; Create shipment checks everything."""
    kept = {key: values for key, values in form.items() if key not in ("form_token", "_action", "draft_id")}
    text = json.dumps(kept)
    if len(text) > MAX_DRAFT:
        db.rollback()
        return _form_page(request, db, None, header, raw_legs, "The draft is too large to save.")
    order_id = header.get("order_id", "")
    order_id = int(order_id) if order_id.isdigit() and db.get(PurchaseOrder, int(order_id)) else None
    draft = db.get(ShipmentDraft, int(header["draft_id"])) if header["draft_id"].isdigit() else None
    if draft is None:
        draft = ShipmentDraft(created_by=user.id)
    draft.order_id, draft.form, draft.saved_by_name = order_id, text, user.name or user.email
    db.add(draft)
    db.flush()
    idempotency.done(db, token, "/shipments")
    flash(request, "Saved for later as a draft. It doesn't count anywhere until you create the shipment.")
    return RedirectResponse("/shipments", status_code=303)


def _get_draft(db: Session, draft_id: int) -> ShipmentDraft:
    draft = db.get(ShipmentDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return draft


@router.get("/drafts/{draft_id}")
def open_draft(draft_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("shipments.create"))):
    """A draft back in the new shipment form, as it was saved."""
    draft = _get_draft(db, draft_id)
    header, raw_legs = read_post(draft.fields)
    header["draft_id"] = str(draft.id)
    return _form_page(request, db, None, header, raw_legs)


@router.post("/drafts/{draft_id}/delete")
def delete_draft(draft_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("shipments.create"))):
    db.delete(_get_draft(db, draft_id))
    flash(request, "Draft deleted.")
    return RedirectResponse("/shipments", status_code=303)


@router.get("/fba-lookup")
def fba_lookup(fba_id: str = "", destination: str = "amazon_uk", db: Session = Depends(get_db),
               user: User = Depends(require("shipments.create"))):
    """For the form: the FC code (and an address used before for that FC) for an FBA shipment ID."""
    try:
        fba_id = clean_fba_id(fba_id, destination if destination in AMAZON_DESTINATIONS else "amazon_uk") or ""
    except ShipmentError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if not fba_id:
        return JSONResponse({"error": "Enter the FBA shipment ID first."}, status_code=400)
    marketplace = destination_marketplace(destination) or "UK"
    try:
        found = amazon.fetch_inbound_details([fba_id], marketplace).get(fba_id)
    except Exception:  # noqa: BLE001 - shown to the user, never fatal
        return JSONResponse({"error": "Amazon didn't answer (the app may need the Amazon Fulfillment role)."}, status_code=502)
    if found is None:
        return JSONResponse({"error": f"Amazon doesn't know {fba_id} in {marketplace}."}, status_code=404)
    address = known_address(db, found.fc_code) if found.fc_code else None
    try:
        reference = amazon_reference.lookup(db, fba_id, marketplace)
        reference_message = "" if reference else "Amazon reference unavailable. Enter it manually, or retry after the next Amazon sync."
    except Exception:
        reference = None
        reference_message = "Amazon reference lookup failed. Your entered reference is retained; you can retry or enter it manually."
    return {"fba_id": fba_id, "fc_code": found.fc_code, "status": found.status, "address": address,
            "amazon_reference_id": reference, "reference_message": reference_message}


@router.get("/{shipment_id}/edit")
def edit_shipment_page(
    shipment_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("shipments.edit"))
):
    shipment = _get_shipment(db, shipment_id)
    if shipment.cancelled:
        flash(request, "Cancelled shipments can't be edited.", "error")
        return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    return _form_page(request, db, shipment, _values_for(shipment), _legs_for(shipment))


@router.post("/{shipment_id}/edit")
def edit_shipment(
    shipment_id: int,
    request: Request,
    form: dict = Depends(posted_form),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.edit")),
):
    shipment = _get_shipment(db, shipment_id)
    if shipment.cancelled:
        flash(request, "Cancelled shipments can't be edited.", "error")
        return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    header, raw_legs = read_post(form)
    token = _one(form, "form_token")
    if (again := idempotency.claim(db, token, user, "shipment:edit")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    before = shipment_snapshot(shipment)
    paid_before = shipment.freight_paid_on
    try:
        order = _apply(db, shipment, header, raw_legs, user, is_new=False)
    except (ShipmentError, OrderError) as exc:
        db.rollback()
        return _form_page(request, db, _get_shipment(db, shipment_id), header, raw_legs, str(exc))
    db.flush()
    sync_order_shipped(order)
    db.refresh(shipment, ["legs"])
    changed = changes(before, shipment_snapshot(shipment))
    for message in changed:
        log(order, "shipment", f"{shipment.shipment_number}: {message}", user, shipment=shipment)
    warning = None
    if changed:
        warning = _asana(order, asana.shipment_comment(shipment, user.name or user.email, created=False), user)
    _transit_prompt(request, shipment, paid_before)
    _done(request, f"Saved {shipment.shipment_number}.", warning)
    idempotency.done(db, token, f"/shipments/{shipment.id}")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


# ---------------------------------------------------------------- shipment page and actions


def _carton_tracking_rows(leg, page, size=50):
    total = leg.total_cartons
    pages = max(1, (total + size - 1) // size)
    page = min(max(page, 1), pages)
    start, end = (page - 1) * size + 1, min(page * size, total)
    saved = {t.carton_number: t.number for t in leg.tracking if t.carton_number is not None}
    rows, offset = [], 0
    for group in leg.cartons:
        for number in range(max(start, offset + 1), min(end, offset + group.cartons) + 1):
            rows.append({"number": number, "group": group, "tracking": saved.get(number, "")})
        offset += group.cartons
    return rows, page, pages


@router.post("/{shipment_id}/internal-notes")
def save_internal_notes(shipment_id: int, request: Request, internal_notes: str = Form(""), db: Session = Depends(get_db),
                        user: User = Depends(require("shipments.edit"))):
    """Private reminders, at any status (Received and Cancelled too); logged."""
    from app.services import internal_notes as notes
    shipment = _get_shipment(db, shipment_id)
    try:
        changed = notes.save(shipment, internal_notes, user, shipment.order, shipment)
    except notes.NotesError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/shipments/{shipment.id}#internal-notes", status_code=303)
    db.commit()
    flash(request, "Internal notes saved." if changed else "No change to the internal notes.")
    return RedirectResponse(f"/shipments/{shipment.id}#internal-notes", status_code=303)


@router.get("/{shipment_id}/legs/{leg_id}/tracking")
def carton_tracking_page(shipment_id: int, leg_id: int, request: Request, page: int = 1,
    db: Session = Depends(get_db), user: User = Depends(current_user)):
    shipment = _get_shipment(db, shipment_id)
    leg = _get_leg(shipment, leg_id)
    from app.services.paging import page_size, paginate
    size = page_size(request, db)
    rows, page, pages = _carton_tracking_rows(leg, page, size)
    return templates.TemplateResponse(request, "carton_tracking.html", {
        "s": shipment, "leg": leg, "rows": rows, "page": page, "pages": pages,
        "pager": paginate(leg.total_cartons, page, size, f"/shipments/{shipment.id}/legs/{leg.id}/tracking"),
        "can_edit": can(user, "shipments.edit") and not shipment.cancelled,
        "historical": [t.number for t in leg.tracking if t.carton_number is None],
    })


@router.post("/{shipment_id}/legs/{leg_id}/tracking")
def save_carton_tracking(shipment_id: int, leg_id: int, request: Request,
    form: dict = Depends(posted_form), db: Session = Depends(get_db),
    user: User = Depends(require("shipments.edit"))):
    shipment = _get_shipment(db, shipment_id)
    leg = _get_leg(shipment, leg_id)
    page = int(_one(form, "page")) if _one(form, "page").isdigit() else 1
    back = RedirectResponse(f"/shipments/{shipment_id}/legs/{leg_id}/tracking?page={page}", status_code=303)
    if shipment.cancelled:
        flash(request, "Cancelled shipments can't be edited.", "error")
        return back
    checked = {}
    try:
        for key in form:
            if not key.startswith("carton-"):
                continue
            index = key[7:]
            if not index.isdigit() or not 1 <= int(index) <= leg.total_cartons:
                raise ShipmentError("That carton isn't on this destination. Reload the page.")
            numbers = parse_tracking(_one(form, key))
            if len(numbers) > 1:
                raise ShipmentError(f"Carton {index}: enter one tracking number.")
            checked[int(index)] = numbers[0] if numbers else None
    except ShipmentError as exc:
        flash(request, str(exc), "error")
        return back
    saved = {t.carton_number: t for t in leg.tracking if t.carton_number is not None}
    changed = 0
    for index, number in checked.items():
        old = saved.get(index)
        if old and old.number == number or old is None and number is None:
            continue
        changed += 1
        if old and number:
            old.number = number
        elif old:
            leg.tracking.remove(old)
        elif number:
            leg.tracking.append(ShipmentTracking(carton_number=index, position=index - 1, number=number))
    if changed:
        log(shipment.order, "shipment", f"{shipment.shipment_number} {leg.destination_label}: tracking updated for {changed} carton(s)", user, shipment=shipment)
        warning = _asana(shipment.order, asana.shipment_comment(shipment, user.name or user.email, created=False), user)
        _done(request, "Carton tracking saved.", warning)
    else:
        flash(request, "Carton tracking is unchanged.")
    return back


@router.post("/{shipment_id}/agreement/{kind}")
def download_freight_agreement(shipment_id: int, kind: str, request: Request,
    db: Session = Depends(get_db), user: User = Depends(require("shipments.edit"))):
    if kind not in {"pdf", "docx"}:
        raise HTTPException(status_code=404)
    shipment = _get_shipment(db, shipment_id)
    try:
        doc = freight_agreement.build(shipment, get_profile(db), agreement.current_terms(db))
        content = agreement.pdf(doc) if kind == "pdf" else agreement.docx(doc)
    except agreement.AgreementError as exc:
        flash(request, str(exc), "error")
    except Exception as exc:
        flash(request, documents.failure(exc, kind, str(shipment_id)), "error")
    else:
        log(shipment.order, "attachment", f"Freight Forwarder Agreement downloaded ({kind})", user, shipment=shipment)
        return documents.download(content, freight_agreement.file_name(shipment, kind), kind)
    return RedirectResponse(f"/shipments/{shipment_id}#freight", status_code=303)


def attachment_path(record):
    return Path(get_settings().upload_dir) / "shipments" / str(record.shipment_id) / record.stored_name


@router.post("/{shipment_id}/attachments")
def upload_attachments(shipment_id: int, request: Request,
    attachments: list[UploadFile] = File([]), document_type: str = Form(""),
    db: Session = Depends(get_db), user: User = Depends(require("shipments.edit"))):
    from app.services.shipment_documents import check_document
    shipment = _get_shipment(db, shipment_id)
    files = [f for f in attachments if f.filename]
    if not files or len(files) > 10:
        raise HTTPException(status_code=400, detail="Choose between 1 and 10 attachments.")
    if len(document_type.strip()) > 60:
        raise HTTPException(status_code=400, detail="The document type is too long.")
    checked = []
    try:
        for upload in files:
            data = upload.file.read(10 * 1024 * 1024 + 1)
            extension, content_type = check_document(upload.filename, data)
            checked.append((upload.filename, data, extension, content_type))
    except OrderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    paths = []
    try:
        for filename, data, extension, content_type in checked:
            record = ShipmentAttachment(shipment_id=shipment_id,
                filename=filename.replace("\\", "/").rsplit("/", 1)[-1][:255],
                stored_name=secrets.token_hex(16) + "." + extension,
                content_type=content_type, size_bytes=len(data), uploaded_by=user.id,
                document_type=document_type.strip() or None)
            path = attachment_path(record)
            path.parent.mkdir(parents=True, exist_ok=True)
            paths.append(path)
            path.write_bytes(data)
            shipment.attachments.append(record)
        log(shipment.order, "attachment", f"Uploaded {len(checked)} shipment attachment(s)", user, shipment=shipment)
        db.commit()
    except Exception:
        db.rollback()
        for path in paths:
            path.unlink(missing_ok=True)
        raise
    flash(request, f"Uploaded {len(checked)} attachment(s).")
    return RedirectResponse(f"/shipments/{shipment_id}#attachments", status_code=303)


def _get_attachment(db, shipment_id, attachment_id):
    _get_shipment(db, shipment_id)
    record = db.get(ShipmentAttachment, attachment_id)
    if record is None or record.shipment_id != shipment_id:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return record


@router.get("/{shipment_id}/attachments/{attachment_id}")
def download_attachment(shipment_id: int, attachment_id: int, view: bool = False,
    db: Session = Depends(get_db), user: User = Depends(current_user)):
    record = _get_attachment(db, shipment_id, attachment_id)
    path = attachment_path(record)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Attachment not found")
    return FileResponse(path, media_type=record.content_type, filename=record.filename,
        content_disposition_type="inline" if view and record.content_type in {"application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp"} else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/{shipment_id}/attachments/{attachment_id}/delete")
def delete_attachment(shipment_id: int, attachment_id: int, request: Request,
    db: Session = Depends(get_db), user: User = Depends(require("shipments.remove_attachments"))):
    record = _get_attachment(db, shipment_id, attachment_id)
    shipment = _get_shipment(db, shipment_id)
    path = attachment_path(record)
    log(shipment.order, "attachment", f"Removed shipment attachment {record.filename}", user, shipment=shipment)
    db.delete(record)
    db.commit()
    path.unlink(missing_ok=True)
    flash(request, "Attachment removed.")
    return RedirectResponse(f"/shipments/{shipment_id}#attachments", status_code=303)


@router.get("/{shipment_id}/signed-agreement")
def legacy_signed_agreement(shipment_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    shipment = _get_shipment(db, shipment_id)
    record = next((a for a in shipment.attachments if a.document_type == "Signed freight agreement"), None)
    if not record:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return RedirectResponse(f"/shipments/{shipment_id}/attachments/{record.id}", status_code=307)


@router.get("/{shipment_id}")
def shipment_page(shipment_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    shipment = _get_shipment(db, shipment_id)
    today = local_today()
    any_direction = can(user, "shipments.status_backward")
    can_receive = can(user, "shipments.receive")
    order = shipment.order
    complete_prompt = request.session.pop("complete_prompt", None) == order.id and order.status == "ready_for_shipment" and order.remaining_units == 0
    transit_prompt = request.session.pop("transit_prompt", None) == shipment.id and any(leg.status == "booked" for leg in shipment.legs)
    freight_prompt = request.session.pop("freight_complete_prompt", None) == shipment.id and order.status == "ready_for_shipment"
    if freight_prompt:
        complete_prompt = False  # the same question, worded for the freight
    return templates.TemplateResponse(
        request,
        "shipment.html",
        {
            "s": shipment,
            "any_direction": any_direction,
            "can_receive": can_receive,
            "shipment_choices": shipment_choices(shipment, any_direction, can_receive, can(user, "shipments.cancel")),
            "leg_choices": {leg.id: leg_choices(leg, any_direction, can_receive) for leg in shipment.legs},
            "is_backwards": is_backwards,
            "status_labels": SHIPMENT_STATUSES,
            "saved_status": request.session.pop("saved_status", None),
            "complete_prompt": complete_prompt and can(user, "orders.submit"),
            "transit_prompt": transit_prompt and can(user, "shipments.edit"),
            "freight_complete_prompt": freight_prompt and can(user, "orders.submit"),
            "freight_summary": freight.summary(shipment),
            "agreement_checks": freight_agreement.checklist(shipment, get_profile(db)),
            "arrival": arrival_note(shipment.eta, today),
            "leg_arrivals": {leg.id: arrival_note(leg.eta, today) for leg in shipment.legs},
            "tracking": {leg.id: [(t.number, tracking_url(leg.courier, t.number)) for t in leg.tracking] for leg in shipment.legs},
            "leg_statuses": {k: v for k, v in LEG_STATUSES.items() if k in MANUAL_LEG_STATUSES},
            "can_edit": can(user, "shipments.edit"),
            "can_delete_attachment": can(user, "shipments.remove_attachments"),
            "can_cancel": can(user, "shipments.cancel"),
            "can_delete": can(user, "shipments.delete"),
            "timeline": sorted(shipment.activity, key=lambda a: (a.created_at is not None, a.created_at, a.id), reverse=True),
            "timeline_shown": 8,
        },
    )


@router.post("/{shipment_id}/legs/{leg_id}/status")
def change_leg_status(
    shipment_id: int,
    leg_id: int,
    request: Request,
    status: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.edit")),
):
    """A destination's dropdown (Booked / In transit / Delivered; Received has its own form).
    Super admins: any direction, back from Received too (its receipt is reversed)."""
    shipment = _get_shipment(db, shipment_id)
    leg = _get_leg(shipment, leg_id)
    try:
        if set_leg_status(leg, status, user, can(user, "shipments.status_backward")):
            db.flush()
            _saved(request, f"leg-{leg.id}", _asana(shipment.order, None, user))  # the task's Shipments section
    except ShipmentError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(f"/shipments/{shipment.id}#leg-{leg_id}", status_code=303)


@router.post("/{shipment_id}/status")
def change_shipment_status(
    shipment_id: int,
    request: Request,
    status: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.edit")),
):
    """The shipment's dropdown: Booked / In transit / Delivered for all its destinations, or
    Cancelled (needs shipments.cancel). Super admins: any direction (receipts reversed, a
    cancelled shipment reopened). Received has its own form (receive_shipment)."""
    shipment = _get_shipment(db, shipment_id)
    any_direction = can(user, "shipments.status_backward")
    try:
        if status == "cancelled":
            if not can(user, "shipments.cancel"):
                raise HTTPException(status_code=403, detail="You don't have permission to cancel shipments.")
            if shipment.cancelled:
                return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
            cancel_shipment(shipment, user, any_direction)
            db.flush()
            comment = f"Shipment {shipment.shipment_number} cancelled (by {user.name or user.email})."
        elif set_shipment_status(shipment, status, user, any_direction):
            db.flush()
            comment = None
        else:
            return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    except ShipmentError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    _saved(request, "shipment", _asana(shipment.order, comment, user))
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


@router.post("/{shipment_id}/in-transit")
def freight_paid_in_transit(shipment_id: int, request: Request, db: Session = Depends(get_db),
                            user: User = Depends(require("shipments.edit"))):
    """"Freight is paid. Change status from Booked to In transit?" → Yes: every Booked destination."""
    shipment = _get_shipment(db, shipment_id)
    try:
        moved = booked_to_in_transit(shipment, user)
    except ShipmentError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    if moved:
        db.flush()
        _saved(request, "shipment", _asana(shipment.order, None, user))
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


@router.post("/{shipment_id}/legs/{leg_id}/receive")
def receive_leg_route(
    shipment_id: int,
    leg_id: int,
    request: Request,
    line_id: list[str] = Form([]),
    received: list[str] = Form([]),
    form_token: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.receive")),
):
    """Mark received: the units that actually arrived, per line. Private UK goes into storage."""
    shipment = _get_shipment(db, shipment_id)
    return _receive(request, db, shipment, [_get_leg(shipment, leg_id)], line_id, received, form_token, user)


@router.post("/{shipment_id}/receive")
def receive_shipment_route(
    shipment_id: int,
    request: Request,
    line_id: list[str] = Form([]),
    received: list[str] = Form([]),
    form_token: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.receive")),
):
    """The shipment's dropdown → Received: every destination not received yet, with the units
    that arrived per line."""
    shipment = _get_shipment(db, shipment_id)
    legs = [leg for leg in shipment.legs if leg.status != "received"]
    return _receive(request, db, shipment, legs, line_id, received, form_token, user)


def _receive(request, db, shipment, legs, line_id, received, form_token, user):
    if (again := idempotency.claim(db, form_token, user, "shipment:receive")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    anchor = f"#leg-{legs[0].id}" if len(legs) == 1 else ""
    try:
        if not legs:
            raise ShipmentError("Every destination of this shipment has been received.")
        units: dict[int, int] = {}
        for raw_id, raw_units in zip(line_id, received):
            if not raw_id.isdigit():
                raise ShipmentError("Something went wrong with the form; please reload the page.")
            value = _int(raw_units, "Received units")
            if value is not None:
                units[int(raw_id)] = value
        shortfalls = {leg.id: receive_leg(db, leg, units, user) for leg in legs}
    except (ShipmentError, OrderError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/shipments/{shipment.id}{anchor}", status_code=303)
    db.flush()
    messages, warning = [], None
    for leg in legs:
        comment = asana.received_comment(
            shipment.shipment_number, leg.destination_label, sum(line.received_units or 0 for line in leg.lines),
            leg.total_units, shortfalls[leg.id], user.name or user.email,
        )
        warning = _asana(shipment.order, comment, user) or warning
        message = f"{shipment.shipment_number} {leg.destination_label} received."
        if leg.destination == "private_uk" and storage_automation():
            message += " The units were added to storage."
        if shortfalls[leg.id]:
            message += " Shortfall: " + "; ".join(shortfalls[leg.id]) + "."
        messages.append(message)
    if warning:
        messages.append(warning)
    flash(request, " ".join(messages), "error" if any(shortfalls.values()) or warning else "ok")
    idempotency.done(db, form_token, f"/shipments/{shipment.id}")
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


@router.post("/{shipment_id}/cancel")
def cancel_shipment_route(
    shipment_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("shipments.cancel"))
):
    shipment = _get_shipment(db, shipment_id)
    try:
        cancel_shipment(shipment, user, can(user, "shipments.status_backward"))
    except ShipmentError as exc:
        flash(request, str(exc), "error")
    else:
        db.flush()
        warning = _asana(shipment.order, f"Shipment {shipment.shipment_number} cancelled (by {user.name or user.email}).", user)
        _done(request, f"{shipment.shipment_number} is cancelled; its units go back to the order as not shipped.", warning)
    return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)


@router.post("/{shipment_id}/delete")
def delete_shipment_route(
    shipment_id: int,
    request: Request,
    confirm: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("shipments.delete")),
):
    """Super admins: delete a shipment (storage from its received Private UK legs is reversed)."""
    shipment = _get_shipment(db, shipment_id)
    if confirm.strip().upper() != shipment.shipment_number.upper():
        flash(request, f"Type {shipment.shipment_number} to confirm the delete.", "error")
        return RedirectResponse(f"/shipments/{shipment.id}", status_code=303)
    number, order = shipment.shipment_number, shipment.order
    order_id = order.id
    removed = delete_shipment(db, shipment, user)
    message = f"Deleted {number}."
    if removed:
        message += f" {sum(removed.values()):,} units were taken back out of storage."
    warning = _asana(order, f"Shipment {number} deleted (by {user.name or user.email}).", user)
    _done(request, message, warning)
    return RedirectResponse(f"/orders/{order_id}", status_code=303)
