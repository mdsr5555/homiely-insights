"""DDP delivery destinations (PLAN.md section 6): with DDP the supplier delivers, so instead of
shipments an order lists where it delivers: per destination the address, for Amazon the FBA
shipment ID (required) and the units per SKU. They count as Transit once the order is ready
for shipment, until each is received, the same way as shipment legs.

Carton details (required, as on shipments): the order's carton distribution, as on shipments (services/packing.py): carton types (one SKU or a mix, size,
gross weight, cartons, units per carton) packing exactly the order's units per SKU, and each
destination's contents as cartons of a type (its units per SKU then follow from them). They give
each destination's gross weight, CBM and chargeable weight, for the landed cost (which says it's
incomplete until they're in).
"""
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from app.models import (
    AMAZON_DESTINATIONS,
    SHIPMENT_DESTINATIONS,
    DdpCartonItem,
    DdpCartonType,
    DdpDestination,
    DdpDestinationContent,
    DdpDestinationLine,
    PurchaseOrder,
    StorageMovement,
    User,
)
from app.services.activity import log
from app.services import dates, packing
from app.services.addresses import address_problem
from app.services.orders import OrderError, _int
from app.services.shipments import ShipmentError, required_fba_id, storage_automation

DEST_KEY = re.compile(r"^dest-(\d+)-destination$")
MAX_DESTINATIONS = 10
# Volumetric weight for DDP destinations (no forwarder to set one): L × W × H cm ÷ this, as couriers.
VOLUMETRIC_DIVISOR = 6000


@dataclass
class DestinationInput:
    destination: str
    address: str | None = None
    fba_shipment_id: str | None = None
    fc_code: str | None = None
    contents: dict[int, int] = field(default_factory=dict)  # sku_id -> units
    destination_id: int | None = None  # an existing destination being edited
    cartons: list = field(default_factory=list)  # [packing.Allocation]: cartons of the order's carton types
    eta: date | None = None  # for the DDP Supplier Agreement


def _one(form: Mapping[str, list[str]], key: str) -> str:
    values = form.get(key) or [""]
    return (values[0] or "").strip()


def read_rows(form: Mapping[str, list[str]]) -> list[dict]:
    """The posted destinations (dest-0-destination, dest-0-units-<sku id>, …) as raw text,
    also used to show the form again after a mistake."""
    indexes = sorted(int(m.group(1)) for key in form if (m := DEST_KEY.match(key)))
    rows = []
    for i in indexes:
        prefix = f"dest-{i}-"
        rows.append({
            "index": i,
            "id": _one(form, prefix + "id"),
            "destination": _one(form, prefix + "destination"),
            "address": _one(form, prefix + "address"),
            "fba": _one(form, prefix + "fba").upper(),
            "fc_code": _one(form, prefix + "fc_code").upper()[:10],
            "eta": _one(form, prefix + "eta"),
            "units": {key[len(prefix) + len("units-"):]: _one(form, key) for key in form if key.startswith(prefix + "units-")},
        })
        kinds, counts = form.get(prefix + "content-type") or [], form.get(prefix + "content-cartons") or []
        rows[-1]["contents"] = [{"type": (kinds[n] or "").strip(), "cartons": (counts[n] if n < len(counts) else "").strip()}
                                for n in range(len(kinds)) if (kinds[n] or "").strip() or (n < len(counts) and counts[n].strip())]
    return rows


def parse_row(raw: dict, n: int, sku_ids: set[int]) -> DestinationInput:
    destination = raw["destination"]
    if destination not in SHIPMENT_DESTINATIONS:
        raise OrderError(f"Delivery destination {n}: choose Amazon UK, Amazon FR or Private UK.")
    label = f"Delivery destination {n} ({SHIPMENT_DESTINATIONS[destination]})"
    problem = address_problem(raw["address"], destination)
    if problem:
        raise OrderError(f"{label}: {problem}")
    try:
        fba = required_fba_id(raw["fba"], destination, label)
    except ShipmentError as exc:
        raise OrderError(str(exc)) from exc
    contents: dict[int, int] = {}
    for sku, text in raw["units"].items():
        if not sku.isdigit():
            raise OrderError("Something went wrong with the delivery destinations; please reload the page.")
        units = _int(text, f"{label}: units") or 0
        if units and int(sku) not in sku_ids:
            raise OrderError(f"{label}: that SKU isn't on this order.")
        if units:
            contents[int(sku)] = units
    try:
        eta = dates.parse(raw.get("eta"), f"{label}: ETA")
    except dates.DateError as exc:
        raise OrderError(str(exc)) from exc
    return DestinationInput(
        destination=destination,
        eta=eta,
        address=raw["address"],
        fba_shipment_id=fba,
        fc_code=(raw["fc_code"] or None) if destination in AMAZON_DESTINATIONS else None,
        contents=contents,
        destination_id=int(raw["id"]) if raw["id"].isdigit() else None,
    )


# DDP orders always have carton details (as shipments do): the units of each destination come from them.
CARTONS_NEEDED = "Carton details: add the order's carton types (size, gross weight, units per carton, number of cartons) and allocate their cartons to the delivery destinations."


def check_destinations(
    ordered: Mapping[int, int], names: Mapping[int, str], destinations: Sequence[DestinationInput],
    locked: Mapping[int, int] | None = None, cartons: bool = True,
) -> None:
    """At least one destination, each with units; per SKU, the destinations together can't
    take more than the order has. `locked`: units on destinations already received."""
    if not destinations and not locked:
        raise OrderError("For DDP, add at least one delivery destination (where the supplier delivers).")
    if len(destinations) > MAX_DESTINATIONS:
        raise OrderError(f"Up to {MAX_DESTINATIONS} delivery destinations.")
    totals: dict[int, int] = defaultdict(int, locked or {})
    for n, d in enumerate(destinations, 1):
        if cartons and not any(d.contents.values()):  # without carton details yet, units come later
            raise OrderError(f"Delivery destination {n} ({SHIPMENT_DESTINATIONS[d.destination]}): add at least one unit.")
        for sku_id, units in d.contents.items():
            totals[sku_id] += units
    for sku_id, units in totals.items():
        if units > ordered.get(sku_id, 0):
            raise OrderError(
                f"{names.get(sku_id, 'A SKU')}: {units:,} units across the delivery destinations is more than "
                f"the {ordered.get(sku_id, 0):,} on the order."
            )


def apply_packing(order: PurchaseOrder, ordered_units: Mapping[int, int], raw_types: list[dict], raw_rows: list[dict], destinations: list[DestinationInput],
                  names: Mapping[int, str]) -> "packing.Packing | None":
    """The posted carton details, checked (packing.check, against the order's units per SKU), and
    each posted destination's units per SKU worked out from its cartons. None: no carton details
    (the caller refuses that unless every unit was received already). Raises OrderError."""
    saved = {t.id for t in order.ddp_carton_types if t.id is not None}
    try:
        types = packing.parse_types(raw_types, saved)
    except packing.PackingError as exc:
        raise OrderError(str(exc)) from exc
    received = [d for d in order.ddp_destinations if d.received]
    if not types:
        if any(d.contents for d in received):
            raise OrderError("A received delivery destination has cartons of the carton types, so they can't be removed.")
        return None
    # Units per SKU to pack: the order's, less units on destinations received without cartons.
    ordered: dict[int, int] = defaultdict(int, ordered_units)
    fixed: dict[str, int] = defaultdict(int)
    locked: dict[str, tuple] = {}
    for d in received:
        if not d.contents:
            for line in d.lines:
                ordered[line.sku_id] -= line.units
        for c in d.contents:
            fixed[f"t{c.carton_type_id}"] += c.cartons
            locked[f"t{c.carton_type_id}"] = packing._shape(c.carton_type)
    keys = {row["key"]: t.key for row, t in zip([r for r in raw_types if any(v for k, v in r.items() if k not in ("key", "id", "mix")) or r.get("mix")], types)}
    legs = []
    for n, raw in enumerate(raw_rows, 1):
        legs.append([packing.Allocation(keys.get(c["type"], c["type"]), _int(c["cartons"], f"Delivery destination {n}: number of cartons") or 0)
                     for c in raw.get("contents", [])])
    plan = packing.Packing(types, {s: n for s, n in ordered.items() if n}, legs)
    try:
        packing.check(plan, names, set(names), dict(fixed), locked)
    except packing.PackingError as exc:
        raise OrderError(str(exc).replace("Destination ", "Delivery destination ")
                         .replace("in this shipment", "on the order")) from exc
    for d, allocations in zip(destinations, legs):
        d.contents = packing.destination(plan, allocations)[0]
        d.cartons = allocations
    return plan


def save_packing(order: PurchaseOrder, plan: "packing.Packing | None") -> dict[str, DdpCartonType]:
    """Write the carton types onto the order (saved ones updated in place, so received
    destinations keep theirs); returns them by key. None: no carton details any more."""
    if plan is None:
        order.ddp_carton_types.clear()
        return {}
    existing = {t.id: t for t in order.ddp_carton_types if t.id is not None}
    by_key: dict[str, DdpCartonType] = {}
    keep = []
    for t in plan.types:
        row = existing.get(t.type_id) if t.type_id else None
        if row is None:
            row = DdpCartonType()
            order.ddp_carton_types.append(row)
        row.position = t.position
        row.sku_id, row.units_per_carton = (None, None) if t.mix else (t.sku_id, t.units_per_carton)
        row.length_cm, row.width_cm, row.height_cm = t.length, t.width, t.height
        row.weight_kg, row.cartons = packing.kg(t.weight_kg), t.cartons
        row.items.clear()
        row.items.extend(DdpCartonItem(position=i, sku_id=sku_id, units=n) for i, (sku_id, n) in enumerate(t.mix))
        by_key[t.key] = row
        keep.append(row)
    for row in list(order.ddp_carton_types):
        if all(row is not k for k in keep):
            order.ddp_carton_types.remove(row)
    return by_key


def received_units_by_sku(order: PurchaseOrder) -> dict[int, int]:
    """Units on the order's received destinations (they can't change any more)."""
    totals: dict[int, int] = defaultdict(int)
    for d in order.ddp_destinations:
        if d.received:
            for line in d.lines:
                totals[line.sku_id] += line.units
    return dict(totals)


def apply_destinations(order: PurchaseOrder, destinations: Sequence[DestinationInput], types: Mapping | None = None) -> None:
    """Write the destinations onto the order: existing ones are updated, new ones added,
    and ones no longer posted removed. Received destinations never change. `types`: the saved
    carton types by key (save_packing), for each destination's cartons."""
    existing = {d.id: d for d in order.ddp_destinations if not d.received}
    keep = [d for d in order.ddp_destinations if d.received]
    for d in destinations:
        row = existing.pop(d.destination_id, None) if d.destination_id else None
        if row is None:
            row = DdpDestination()
        row.destination = d.destination
        row.address = d.address
        row.eta = d.eta
        changed = row.fba_shipment_id != d.fba_shipment_id
        if changed:  # Amazon's status was for the old ID
            row.amazon_status, row.amazon_checked_at = None, None
        row.fba_shipment_id = d.fba_shipment_id
        row.fc_code = d.fc_code or (None if changed else row.fc_code)
        row.lines.clear()
        for position, (sku_id, units) in enumerate(d.contents.items()):
            row.lines.append(DdpDestinationLine(position=position, sku_id=sku_id, units=units))
        row.contents.clear()
        if types:
            row.contents.extend(DdpDestinationContent(position=i, cartons=a.cartons, carton_type=types[a.key])
                                for i, a in enumerate(d.cartons))
        keep.append(row)
    order.ddp_destinations[:] = keep
    for position, row in enumerate(order.ddp_destinations):
        row.position = position


def clear_destinations(order: PurchaseOrder) -> None:
    """The order isn't DDP (any more): drop its destinations. Received ones can't go."""
    if any(d.received for d in order.ddp_destinations):
        raise OrderError("Some delivery destinations have been received, so the incoterm can't change from DDP.")
    order.ddp_destinations.clear()
    order.ddp_carton_types.clear()


def default_rows(order: PurchaseOrder, company_address: str) -> list[dict]:
    """The form's destinations: the saved ones, or one per destination in the planned split
    (units from the split; Private UK with our address)."""
    if order.ddp_destinations:
        return [row_for(d, i) for i, d in enumerate(order.ddp_destinations)]
    rows = []
    for destination in order.planned_destinations() or ["private_uk"]:
        units: dict[str, str] = {}
        for line in order.lines:
            planned = line.planned_for(destination) or 0
            if planned:
                units[str(line.sku_id)] = str(int(units.get(str(line.sku_id), "0")) + planned)
        rows.append({
            "index": len(rows), "id": "", "destination": destination, "fba": "", "fc_code": "", "eta": "",
            "address": company_address if destination == "private_uk" else "", "units": units, "received": False,
            "contents": [],
        })
    return rows


def row_for(d: DdpDestination, i: int) -> dict:
    return {
        "index": i, "id": str(d.id), "destination": d.destination, "address": d.address or "",
        "fba": d.fba_shipment_id or "", "fc_code": d.fc_code or "", "eta": dates.fmt(d.eta),
        "units": {str(line.sku_id): str(line.units) for line in d.lines}, "received": d.received, "row": d,
        "contents": [{"type": f"t{c.carton_type_id}", "cartons": str(c.cartons)} for c in d.contents],
    }


def receive_destination(
    session: Session, order: PurchaseOrder, d: DdpDestination, received: Mapping[int, int], user: User | None
) -> list[str]:
    """Mark one delivery destination received with these units per line (line id -> units).
    Private UK units go into storage (only with STORAGE_AUTOMATION). Returns warnings about any shortfall."""
    if d.received:
        raise OrderError(f"{d.destination_label} has already been received.")
    if not d.lines:
        raise OrderError(f"{d.destination_label} has no units yet: add the order's carton details (Edit) first.")
    if order.status not in ("ready_for_shipment", "completed"):
        raise OrderError("Mark the order ready for shipment first.")
    shortfalls = []
    for line in d.lines:
        units = received.get(line.id)
        if units is None:
            raise OrderError(f"Enter the units received for {line.sku.display_sku}.")
        if units < 0 or units > 10_000_000:
            raise OrderError(f"{line.sku.display_sku}: enter a number of units from 0 up.")
        line.received_units = units
        if units < line.units:
            shortfalls.append(f"{line.sku.display_sku}: {line.units - units:,} short")
        if d.destination == "private_uk" and units > 0 and storage_automation():
            session.add(StorageMovement(
                sku_id=line.sku_id, type="received", quantity=units, order_id=order.id,
                created_by=user.id if user else None,
                note=f"Received from {order.po_number} (DDP, {d.destination_label})",
            ))
    d.received_at = datetime.now(UTC)
    message = f"DDP delivery to {d.destination_label} received: {d.total_received:,} of {d.total_units:,} units"
    if shortfalls:
        message += " (" + "; ".join(shortfalls) + ")"
    if d.destination == "private_uk" and storage_automation():
        message += ", added to storage"
    log(order, "shipment", message, user)
    return shortfalls
