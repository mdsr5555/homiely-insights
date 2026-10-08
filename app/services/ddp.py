"""DDP delivery destinations (PLAN.md section 6): with DDP the supplier delivers, so instead of
shipments an order lists where it delivers: per destination the address, for Amazon the FBA
shipment ID (required) and the units per SKU. They count as Transit once the order is ready
for shipment, until each is received, the same way as shipment legs.
"""
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models import (
    AMAZON_DESTINATIONS,
    SHIPMENT_DESTINATIONS,
    DdpDestination,
    DdpDestinationLine,
    PurchaseOrder,
    StorageMovement,
    User,
)
from app.services.activity import log
from app.services.addresses import address_problem
from app.services.orders import OrderError, _int
from app.services.shipments import ShipmentError, required_fba_id

DEST_KEY = re.compile(r"^dest-(\d+)-destination$")
MAX_DESTINATIONS = 10


@dataclass
class DestinationInput:
    destination: str
    address: str | None = None
    fba_shipment_id: str | None = None
    fc_code: str | None = None
    contents: dict[int, int] = field(default_factory=dict)  # sku_id -> units
    destination_id: int | None = None  # an existing destination being edited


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
            "units": {key[len(prefix) + len("units-"):]: _one(form, key) for key in form if key.startswith(prefix + "units-")},
        })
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
    return DestinationInput(
        destination=destination,
        address=raw["address"],
        fba_shipment_id=fba,
        fc_code=(raw["fc_code"] or None) if destination in AMAZON_DESTINATIONS else None,
        contents=contents,
        destination_id=int(raw["id"]) if raw["id"].isdigit() else None,
    )


def check_destinations(
    ordered: Mapping[int, int], names: Mapping[int, str], destinations: Sequence[DestinationInput],
    locked: Mapping[int, int] | None = None,
) -> None:
    """At least one destination, each with units; per SKU, the destinations together can't
    take more than the order has. `locked`: units on destinations already received."""
    if not destinations and not locked:
        raise OrderError("For DDP, add at least one delivery destination (where the supplier delivers).")
    if len(destinations) > MAX_DESTINATIONS:
        raise OrderError(f"Up to {MAX_DESTINATIONS} delivery destinations.")
    totals: dict[int, int] = defaultdict(int, locked or {})
    for n, d in enumerate(destinations, 1):
        if not any(d.contents.values()):
            raise OrderError(f"Delivery destination {n} ({SHIPMENT_DESTINATIONS[d.destination]}): add at least one unit.")
        for sku_id, units in d.contents.items():
            totals[sku_id] += units
    for sku_id, units in totals.items():
        if units > ordered.get(sku_id, 0):
            raise OrderError(
                f"{names.get(sku_id, 'A SKU')}: {units:,} units across the delivery destinations is more than "
                f"the {ordered.get(sku_id, 0):,} on the order."
            )


def received_units_by_sku(order: PurchaseOrder) -> dict[int, int]:
    """Units on the order's received destinations (they can't change any more)."""
    totals: dict[int, int] = defaultdict(int)
    for d in order.ddp_destinations:
        if d.received:
            for line in d.lines:
                totals[line.sku_id] += line.units
    return dict(totals)


def apply_destinations(order: PurchaseOrder, destinations: Sequence[DestinationInput]) -> None:
    """Write the destinations onto the order: existing ones are updated, new ones added,
    and ones no longer posted removed. Received destinations never change."""
    existing = {d.id: d for d in order.ddp_destinations if not d.received}
    keep = [d for d in order.ddp_destinations if d.received]
    for d in destinations:
        row = existing.pop(d.destination_id, None) if d.destination_id else None
        if row is None:
            row = DdpDestination()
        row.destination = d.destination
        row.address = d.address
        changed = row.fba_shipment_id != d.fba_shipment_id
        if changed:  # Amazon's status was for the old ID
            row.amazon_status, row.amazon_checked_at = None, None
        row.fba_shipment_id = d.fba_shipment_id
        row.fc_code = d.fc_code or (None if changed else row.fc_code)
        row.lines.clear()
        for position, (sku_id, units) in enumerate(d.contents.items()):
            row.lines.append(DdpDestinationLine(position=position, sku_id=sku_id, units=units))
        keep.append(row)
    order.ddp_destinations[:] = keep
    for position, row in enumerate(order.ddp_destinations):
        row.position = position


def clear_destinations(order: PurchaseOrder) -> None:
    """The order isn't DDP (any more): drop its destinations. Received ones can't go."""
    if any(d.received for d in order.ddp_destinations):
        raise OrderError("Some delivery destinations have been received, so the incoterm can't change from DDP.")
    order.ddp_destinations.clear()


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
            "index": len(rows), "id": "", "destination": destination, "fba": "", "fc_code": "",
            "address": company_address if destination == "private_uk" else "", "units": units, "received": False,
        })
    return rows


def row_for(d: DdpDestination, i: int) -> dict:
    return {
        "index": i, "id": str(d.id), "destination": d.destination, "address": d.address or "",
        "fba": d.fba_shipment_id or "", "fc_code": d.fc_code or "",
        "units": {str(line.sku_id): str(line.units) for line in d.lines}, "received": d.received, "row": d,
    }


def receive_destination(
    session: Session, order: PurchaseOrder, d: DdpDestination, received: Mapping[int, int], user: User | None
) -> list[str]:
    """Mark one delivery destination received with these units per line (line id -> units).
    Private UK units go into storage. Returns warnings about any shortfall."""
    if d.received:
        raise OrderError(f"{d.destination_label} has already been received.")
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
        if d.destination == "private_uk" and units > 0:
            session.add(StorageMovement(
                sku_id=line.sku_id, type="received", quantity=units, order_id=order.id,
                created_by=user.id if user else None,
                note=f"Received from {order.po_number} (DDP, {d.destination_label})",
            ))
    d.received_at = datetime.now(UTC)
    message = f"DDP delivery to {d.destination_label} received: {d.total_received:,} of {d.total_units:,} units"
    if shortfalls:
        message += " (" + "; ".join(shortfalls) + ")"
    if d.destination == "private_uk":
        message += ", added to storage"
    log(order, "shipment", message, user)
    return shortfalls
