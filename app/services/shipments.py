"""Shipments: goods from a purchase order on their way to Amazon or our storage unit
(PLAN.md sections 6 and 9), plus the Transit and Storage figures for the Stock tab.
"""
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.models import (
    AMAZON_DESTINATIONS,
    AMAZON_INBOUND_STATUSES,
    SHIPMENT_STATUSES,
    TRANSIT_STATUSES,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentHistory,
    ShipmentLine,
    StorageMovement,
    User,
)

DEFAULT_TRANSIT_DAYS = 60  # ETA = dispatch date + this, unless changed
# Orders you can ship from (as long as they still have unshipped units).
SHIPPABLE_ORDER_STATUSES = ("shipped",)
# Statuses an admin can pick by hand. Received only comes from "Mark received".
MANUAL_SHIPMENT_STATUSES = ("booked", "in_transit", "delivered", "cancelled")
FBA_SHIPMENT_ID = re.compile(r"^FBA[0-9A-Z]{5,17}$")
TRACKING_NUMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,59}$")

# Tracking pages for the couriers we know ({} = the tracking number, URL-encoded).
TRACKING_URLS = {
    "dpd": "https://track.dpd.co.uk/parcels/{}",
    "ups": "https://www.ups.com/track?loc=en_GB&tracknum={}",
    "dhl": "https://www.dhl.com/gb-en/home/tracking/tracking-express.html?submit=1&tracking-id={}",
    "fedex": "https://www.fedex.com/fedextrack/?trknbr={}",
    "royal_mail": "https://www.royalmail.com/track-your-item#/tracking-results/{}",
    "evri": "https://www.evri.com/track/parcel/{}",
}


class ShipmentError(ValueError):
    """A problem with what was entered; the message is shown to the user."""


# ---------------------------------------------------------------- numbers, tracking, dates


def format_shipment_number(year: int, seq: int) -> str:
    """SH-2026-007"""
    return f"SH-{year}-{seq:03d}"


def next_shipment_number(session: Session, year: int) -> tuple[int, str]:
    last = session.scalar(select(func.max(Shipment.seq)).where(Shipment.year == year))
    seq = (last or 0) + 1
    return seq, format_shipment_number(year, seq)


def parse_tracking(text: str) -> list[str]:
    """Tracking numbers pasted one per line, or separated by spaces or commas. Duplicates
    are dropped; anything that doesn't look like a tracking number is an error."""
    numbers: list[str] = []
    for raw in re.split(r"[\s,;]+", text or ""):
        number = raw.strip()
        if not number:
            continue
        if not TRACKING_NUMBER.match(number):
            raise ShipmentError(f"\"{number[:40]}\" doesn't look like a tracking number (letters, digits and dashes only).")
        if number not in numbers:
            numbers.append(number)
    if len(numbers) > 200:
        raise ShipmentError("That's more than 200 tracking numbers.")
    return numbers


def tracking_url(courier: str | None, number: str) -> str | None:
    """The courier's tracking page for this number, or None for Other / no courier."""
    template = TRACKING_URLS.get(courier or "")
    return template.format(quote(number, safe="")) if template else None


def default_eta(dispatch: date | None) -> date | None:
    return dispatch + timedelta(days=DEFAULT_TRANSIT_DAYS) if dispatch else None


def check_dates(dispatch: date | None, eta: date | None) -> None:
    if dispatch and eta and eta < dispatch:
        raise ShipmentError("The ETA can't be before the dispatch date.")


def clean_fba_id(value: str, destination: str) -> str | None:
    """FBA shipment IDs are only for Amazon destinations; they look like FBA15K2X9QZ1."""
    value = (value or "").strip().upper()
    if destination not in AMAZON_DESTINATIONS or not value:
        return None
    if not FBA_SHIPMENT_ID.match(value):
        raise ShipmentError("The FBA shipment ID should look like FBA15K2X9QZ1 (from Seller Central).")
    return value


def arrival_note(eta: date | None, today: date) -> tuple[str, bool]:
    """("arrives in 12 days" / "arrives today" / "3 days overdue", overdue?)."""
    if eta is None:
        return "no ETA", False
    days = (eta - today).days
    if days > 1:
        return f"arrives in {days} days", False
    if days == 1:
        return "arrives tomorrow", False
    if days == 0:
        return "arrives today", False
    return f"{-days} day{'s' if days != -1 else ''} overdue", True


# ---------------------------------------------------------------- what's left to ship


def _active_shipments(order: PurchaseOrder, exclude_id: int | None = None) -> list[Shipment]:
    return [s for s in order.shipments if s.status != "cancelled" and s.id != exclude_id]


def ordered_by_sku(order: PurchaseOrder) -> dict[int, int]:
    totals: dict[int, int] = defaultdict(int)
    for line in order.lines:
        totals[line.sku_id] += line.units
    return dict(totals)


def shipped_by_sku(order: PurchaseOrder, exclude_id: int | None = None, destination: str | None = None) -> dict[int, int]:
    """sku_id -> units on the order's shipments (not cancelled), optionally for one destination."""
    totals: dict[int, int] = defaultdict(int)
    for shipment in _active_shipments(order, exclude_id):
        if destination and shipment.destination != destination:
            continue
        for line in shipment.lines:
            totals[line.sku_id] += line.units
    return dict(totals)


def remaining_by_sku(order: PurchaseOrder, exclude_id: int | None = None) -> dict[int, int]:
    """sku_id -> units of the order not on any (other) shipment yet."""
    shipped = shipped_by_sku(order, exclude_id)
    return {sku_id: max(units - shipped.get(sku_id, 0), 0) for sku_id, units in ordered_by_sku(order).items()}


def default_contents(order: PurchaseOrder, destination: str, exclude_id: int | None = None) -> dict[int, int]:
    """sku_id -> suggested units for a new shipment: what's left to ship, or, when the order
    line has a planned split, what's left of the plan for this destination (0 if none was
    planned for it); never more than what's left overall."""
    remaining = remaining_by_sku(order, exclude_id)
    sent_there = shipped_by_sku(order, exclude_id, destination)
    planned: dict[int, int] = defaultdict(int)
    has_plan: set[int] = set()
    for line in order.lines:
        if line.allocated_units:
            planned[line.sku_id] += line.planned_for(destination) or 0
            has_plan.add(line.sku_id)
    contents = {}
    for sku_id, left in remaining.items():
        if sku_id in has_plan:
            left = min(left, max(planned[sku_id] - sent_there.get(sku_id, 0), 0))
        contents[sku_id] = left
    return contents


@dataclass(frozen=True)
class Cartons:
    cartons: int | None
    length: Decimal | None
    width: Decimal | None
    height: Decimal | None
    weight_kg: Decimal | None  # total


def default_cartons(order: PurchaseOrder, contents: Mapping[int, int]) -> Cartons:
    """Cartons for these contents, from the order lines' packing details (where known)."""
    count = 0
    weight = Decimal("0")
    known = False
    size: tuple | None = None
    for line in order.lines:
        units = contents.get(line.sku_id, 0)
        if not units or not line.units_per_carton:
            continue
        known = True
        n = math.ceil(units / line.units_per_carton)
        count += n
        if line.carton_weight_kg:
            weight += n * line.carton_weight_kg
        if size is None and line.carton_length_cm and line.carton_width_cm and line.carton_height_cm:
            size = (line.carton_length_cm, line.carton_width_cm, line.carton_height_cm)
    length, width, height = size or (None, None, None)
    return Cartons(count if known else None, length, width, height, weight if weight else None)


def check_contents(order: PurchaseOrder, contents: Mapping[int, int], exclude_id: int | None = None) -> None:
    """Every unit must come from the order, and no SKU can ship more than is left."""
    remaining = remaining_by_sku(order, exclude_id)
    names = {line.sku_id: line.sku.seller_sku for line in order.lines}
    if not any(units > 0 for units in contents.values()):
        raise ShipmentError("Add at least one unit to the shipment.")
    for sku_id, units in contents.items():
        if units < 0:
            raise ShipmentError("Units can't be negative.")
        if sku_id not in remaining:
            raise ShipmentError("That SKU isn't on this order.")
        if units > remaining[sku_id]:
            raise ShipmentError(
                f"{names.get(sku_id, 'A SKU')}: {units:,} units is more than the {remaining[sku_id]:,} "
                "left to ship on this order."
            )


# ---------------------------------------------------------------- statuses


def _user_fields(user: User | None) -> dict:
    return {
        "user_id": user.id if user else None,
        "user_name": (user.name or user.email) if user else "Automatic",
    }


def set_shipment_status(shipment: Shipment, status: str, user: User | None) -> bool:
    if status not in SHIPMENT_STATUSES:
        raise ShipmentError("Choose a status.")
    if status == shipment.status:
        return False
    shipment.history.append(ShipmentHistory(from_status=shipment.status, to_status=status, **_user_fields(user)))
    shipment.status = status
    return True


def sync_order_shipped(order: PurchaseOrder) -> None:
    """Set each order line's shipped units from the order's shipments (not cancelled)."""
    shipped = shipped_by_sku(order)
    lines_by_sku: dict[int, list] = defaultdict(list)
    for line in order.lines:
        lines_by_sku[line.sku_id].append(line)
    for sku_id, lines in lines_by_sku.items():
        left = shipped.get(sku_id, 0)
        for i, line in enumerate(lines):
            take = left if i == len(lines) - 1 else min(left, line.units)
            line.shipped_units = take
            left -= take


def all_received(order: PurchaseOrder) -> bool:
    """Every unit is on a shipment and every (non-cancelled) shipment is received: the
    order page then suggests marking the order completed. Statuses never change by
    themselves (PLAN.md section 9)."""
    active = _active_shipments(order)
    return bool(active) and order.remaining_units == 0 and all(s.status == "received" for s in active)


def receive(session: Session, shipment: Shipment, received: Mapping[int, int], user: User | None) -> list[str]:
    """Mark the shipment received with these units per line (line id -> units). Units for
    Private UK go into storage. Returns warnings about any shortfall."""
    if shipment.status in ("received", "cancelled"):
        raise ShipmentError(f"This shipment is already {shipment.status_label.lower()}.")
    shortfalls = []
    for line in shipment.lines:
        units = received.get(line.id)
        if units is None:
            raise ShipmentError(f"Enter the units received for {line.sku.seller_sku}.")
        if units < 0 or units > 10_000_000:
            raise ShipmentError(f"{line.sku.seller_sku}: enter a number of units from 0 up.")
        line.received_units = units
        if units < line.units:
            shortfalls.append(f"{line.sku.seller_sku}: {line.units - units:,} short")
        if shipment.destination == "private_uk" and units > 0:
            session.add(
                StorageMovement(
                    sku_id=line.sku_id,
                    type="received",
                    quantity=units,
                    shipment_id=shipment.id,
                    created_by=user.id if user else None,
                    note=f"Received from {shipment.shipment_number}",
                )
            )
    set_shipment_status(shipment, "received", user)
    shipment.received_at = datetime.now(UTC)
    sync_order_shipped(shipment.order)
    return shortfalls


# ---------------------------------------------------------------- Stock tab figures


def transit_units(session: Session, sku_ids: Sequence[int]) -> dict[int, int]:
    """sku_id -> units on Booked / In transit / Delivered shipments, except Amazon-bound ones
    that Amazon already counts as inbound (they're in the Inbound figure instead)."""
    totals: dict[int, int] = dict.fromkeys(sku_ids, 0)
    if not sku_ids:
        return totals
    rows = session.execute(
        select(
            ShipmentLine.sku_id, ShipmentLine.units, Shipment.destination,
            Shipment.fba_shipment_id, Shipment.amazon_status,
        )
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .where(ShipmentLine.sku_id.in_(sku_ids), Shipment.status.in_(TRANSIT_STATUSES))
    )
    for sku_id, units, destination, fba_id, amazon_status in rows:
        if destination in AMAZON_DESTINATIONS and fba_id and amazon_status in AMAZON_INBOUND_STATUSES:
            continue
        totals[sku_id] += units
    # DDP orders have no shipments: once marked Shipped, all their units are on the way
    # (to the destinations in the planned split) until the order is completed.
    for sku_id, units in session.execute(
        select(PurchaseOrderLine.sku_id, PurchaseOrderLine.units)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
        .where(
            PurchaseOrderLine.sku_id.in_(sku_ids),
            PurchaseOrder.status == "shipped",
            PurchaseOrder.incoterm == "DDP",
        )
    ):
        totals[sku_id] += units
    return totals


def missing_fba_ids(session: Session, sku_ids: Sequence[int]) -> dict[int, list[str]]:
    """sku_id -> numbers of its Amazon-bound shipments on the way without an FBA shipment ID."""
    found: dict[int, list[str]] = defaultdict(list)
    if not sku_ids:
        return found
    rows = session.execute(
        select(ShipmentLine.sku_id, Shipment.shipment_number)
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .where(
            ShipmentLine.sku_id.in_(sku_ids),
            Shipment.status.in_(TRANSIT_STATUSES),
            Shipment.destination.in_(AMAZON_DESTINATIONS),
            Shipment.fba_shipment_id.is_(None),
        )
        .order_by(Shipment.id)
    )
    for sku_id, number in rows:
        if number not in found[sku_id]:
            found[sku_id].append(number)
    return found


def storage_units(session: Session, sku_ids: Sequence[int]) -> dict[int, int]:
    """sku_id -> units in the storage unit: the latest count, plus every movement after it."""
    totals: dict[int, int] = dict.fromkeys(sku_ids, 0)
    if not sku_ids:
        return totals
    rows = session.execute(
        select(StorageMovement.sku_id, StorageMovement.type, StorageMovement.quantity)
        .where(StorageMovement.sku_id.in_(sku_ids))
        .order_by(StorageMovement.created_at, StorageMovement.id)
    )
    for sku_id, kind, quantity in rows:
        totals[sku_id] = quantity if kind == "count" else totals[sku_id] + quantity
    return {sku_id: max(units, 0) for sku_id, units in totals.items()}


def shipments_for_sku(session: Session, sku_id: int, statuses: Sequence[str] = TRANSIT_STATUSES) -> list[tuple[Shipment, int]]:
    """(shipment, units of this SKU on it), soonest ETA first."""
    rows = session.execute(
        select(Shipment, func.sum(ShipmentLine.units))
        .join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
        .where(ShipmentLine.sku_id == sku_id, Shipment.status.in_(statuses))
        .group_by(Shipment.id)
        .order_by(Shipment.eta.is_(None), Shipment.eta, Shipment.id)
    ).all()
    return [(shipment, int(units)) for shipment, units in rows]


def destination_marketplace(destination: str) -> str | None:
    """amazon_uk -> UK, amazon_fr -> FR, private_uk -> None."""
    return {"amazon_uk": "UK", "amazon_fr": "FR"}.get(destination)


# ---------------------------------------------------------------- DDP orders, deleting orders


def ddp_storage_in(session: Session, order: PurchaseOrder, user: User | None) -> int:
    """A DDP order completed: its units planned for Private UK go into storage (Amazon-bound
    units are left to Amazon's own inbound figures). Returns units added."""
    added = 0
    for line in order.lines:
        units = line.split_private_uk or 0
        if units > 0:
            session.add(StorageMovement(
                sku_id=line.sku_id, type="received", quantity=units, order_id=order.id,
                created_by=user.id if user else None, note=f"DDP order {order.po_number} completed",
            ))
            added += units
    return added


def _net_storage(session: Session, *conditions) -> dict[int, int]:
    """sku_id -> net units the matching storage movements added (adjust / received)."""
    totals: dict[int, int] = defaultdict(int)
    for sku_id, quantity in session.execute(
        select(StorageMovement.sku_id, StorageMovement.quantity).where(
            StorageMovement.type != "count", *conditions
        )
    ):
        totals[sku_id] += quantity
    return {sku_id: units for sku_id, units in totals.items() if units}


def ddp_storage_out(session: Session, order: PurchaseOrder, user: User | None, note: str) -> int:
    """Undo the storage a DDP order added (e.g. when a super admin moves it back from
    Completed). Adds reversing ledger entries; returns units removed."""
    session.flush()
    removed = 0
    for sku_id, units in _net_storage(session, StorageMovement.order_id == order.id).items():
        session.add(StorageMovement(
            sku_id=sku_id, type="adjust", quantity=-units, order_id=order.id,
            created_by=user.id if user else None, note=note,
        ))
        removed += units
    return removed


def after_status_change(session: Session, order: PurchaseOrder, old: str | None, user: User | None) -> None:
    """Keep storage right when a DDP order enters or leaves Completed."""
    if not order.is_ddp or old == order.status:
        return
    if order.status == "completed":
        ddp_storage_in(session, order, user)
    elif old == "completed":
        ddp_storage_out(session, order, user, f"Reversed: {order.po_number} moved back from Completed")


def reverse_order_storage(session: Session, order: PurchaseOrder, user: User | None) -> dict[int, int]:
    """Before deleting an order: reverse every unit its received Private UK shipments (and,
    for DDP, its completion) added to storage, so stock stays correct. The reversing entries
    stay in the ledger; links to the deleted order and shipments are cleared.
    Returns sku_id -> units removed."""
    session.flush()
    shipment_ids = [s.id for s in order.shipments]
    conditions = [StorageMovement.order_id == order.id]
    if shipment_ids:
        conditions.append(StorageMovement.shipment_id.in_(shipment_ids))
    net = _net_storage(session, or_(*conditions))
    for sku_id, units in net.items():
        session.add(StorageMovement(
            sku_id=sku_id, type="adjust", quantity=-units, created_by=user.id if user else None,
            note=f"Reversed: order {order.po_number} deleted",
        ))
    session.execute(
        update(StorageMovement).where(or_(*conditions)).values(order_id=None, shipment_id=None)
    )
    return net
