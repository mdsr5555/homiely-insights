"""Shipments: goods from a purchase order on their way to Amazon or our storage unit, in one
or more destination legs (PLAN.md sections 6 and 9), plus the Transit and Storage figures
for the Stock tab.
"""
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.models import (
    AMAZON_DESTINATIONS,
    AMAZON_INBOUND_STATUSES,
    LEG_STATUSES,
    SHIPMENT_DESTINATIONS,
    SHIPMENT_STATUSES,
    TRANSIT_STATUSES,
    DdpDestination,
    DdpDestinationLine,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentCartonGroup,
    ShipmentLeg,
    ShipmentLine,
    ShipmentTracking,
    StorageMovement,
    User,
)
from app.services.activity import log

DEFAULT_TRANSIT_DAYS = 60  # ETA = dispatch date + this, unless changed
# Orders you can ship from (as long as they still have unshipped units). Not DDP orders.
SHIPPABLE_ORDER_STATUSES = ("ready_for_shipment",)
# Leg statuses people pick by hand. Received only comes from "Mark received".
MANUAL_LEG_STATUSES = ("booked", "in_transit", "delivered")
FBA_SHIPMENT_ID = re.compile(r"^FBA[0-9A-Z]{5,17}$")
TRACKING_NUMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,59}$")
MAX_LEGS = 10
MAX_CARTON_GROUPS = 20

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


def check_dates(dispatch: date | None, eta: date | None, label: str = "The ETA") -> None:
    if dispatch and eta and eta < dispatch:
        raise ShipmentError(f"{label} can't be before the dispatch date.")


def clean_fba_id(value: str, destination: str) -> str | None:
    """FBA shipment IDs are only for Amazon destinations; they look like FBA15K2X9QZ1."""
    value = (value or "").strip().upper()
    if destination not in AMAZON_DESTINATIONS or not value:
        return None
    if not FBA_SHIPMENT_ID.match(value):
        raise ShipmentError("The FBA shipment ID should start with FBA, like FBA15K2X9QZ1 (from Seller Central).")
    return value


def required_fba_id(value: str, destination: str, label: str) -> str | None:
    """Like clean_fba_id, but an Amazon destination must have one (to be saved)."""
    fba = clean_fba_id(value, destination)
    if destination in AMAZON_DESTINATIONS and not fba:
        raise ShipmentError(f"{label}: enter the FBA shipment ID (from Seller Central; it starts with FBA).")
    return fba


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
    return [s for s in order.shipments if s.status != "cancelled" and (exclude_id is None or s.id != exclude_id)]


def ordered_by_sku(order: PurchaseOrder) -> dict[int, int]:
    totals: dict[int, int] = defaultdict(int)
    for line in order.lines:
        totals[line.sku_id] += line.units
    return dict(totals)


def shipped_by_sku(order: PurchaseOrder, exclude_id: int | None = None, destination: str | None = None) -> dict[int, int]:
    """sku_id -> units on the order's shipments (not cancelled), optionally for one destination."""
    totals: dict[int, int] = defaultdict(int)
    for shipment in _active_shipments(order, exclude_id):
        for leg in shipment.legs:
            if destination and leg.destination != destination:
                continue
            for line in leg.lines:
                totals[line.sku_id] += line.units
    return dict(totals)


def remaining_by_sku(order: PurchaseOrder, exclude_id: int | None = None) -> dict[int, int]:
    """sku_id -> units of the order not on any (other) shipment yet."""
    shipped = shipped_by_sku(order, exclude_id)
    return {sku_id: max(units - shipped.get(sku_id, 0), 0) for sku_id, units in ordered_by_sku(order).items()}


def default_contents(order: PurchaseOrder, destination: str, exclude_id: int | None = None) -> dict[int, int]:
    """sku_id -> suggested units for a leg to this destination: what's left to ship, or, when
    the order line has a planned split, what's left of the plan for this destination (0 if
    none was planned for it); never more than what's left overall."""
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


@dataclass
class CartonInput:
    cartons: int
    length: Decimal | None = None
    width: Decimal | None = None
    height: Decimal | None = None
    weight_kg: Decimal | None = None  # per carton

    @property
    def cbm(self) -> Decimal | None:
        if not (self.length and self.width and self.height):
            return None
        return (self.length * self.width * self.height * self.cartons / Decimal(1_000_000)).quantize(Decimal("0.001"))

    @property
    def total_weight(self) -> Decimal | None:
        return self.weight_kg * self.cartons if self.weight_kg is not None else None


@dataclass(frozen=True)
class CartonTotals:
    cartons: int
    weight_kg: Decimal
    cbm: Decimal


def carton_totals(groups: Sequence) -> CartonTotals:
    """Total cartons, weight (kg) and volume (m³) of carton groups (CartonInput or the model)."""
    return CartonTotals(
        cartons=sum(g.cartons or 0 for g in groups),
        weight_kg=sum((g.total_weight for g in groups if g.total_weight is not None), Decimal("0")),
        cbm=sum((g.cbm for g in groups if g.cbm is not None), Decimal("0")),
    )


def default_cartons(order: PurchaseOrder, contents: Mapping[int, int]) -> list[CartonInput]:
    """Carton groups for these contents, from the order lines' packing details: lines with
    the same carton size and weight share a group."""
    groups: dict[tuple, CartonInput] = {}
    for line in order.lines:
        units = contents.get(line.sku_id, 0)
        if not units or not line.units_per_carton:
            continue
        key = (line.carton_length_cm, line.carton_width_cm, line.carton_height_cm, line.carton_weight_kg)
        group = groups.setdefault(key, CartonInput(0, *key))
        group.cartons += math.ceil(units / line.units_per_carton)
    return list(groups.values())


@dataclass
class LegInput:
    """One destination leg as posted (checked by check_legs)."""

    destination: str
    address: str | None = None
    fc_code: str | None = None
    fba_shipment_id: str | None = None
    courier: str | None = None
    eta: date | None = None
    tracking: list[str] = field(default_factory=list)
    contents: dict[int, int] = field(default_factory=dict)  # sku_id -> units
    cartons: list[CartonInput] = field(default_factory=list)
    leg_id: int | None = None  # an existing leg being edited


def check_cartons(cartons: Sequence[CartonInput], label: str) -> None:
    """A destination's cartons: at least one size, each with a number of cartons (1 or more),
    all three dimensions and the weight per carton, above 0."""
    if not cartons:
        raise ShipmentError(
            f"{label}: add its cartons (how many, L × W × H in cm and kg per carton). "
            "Every destination with units needs at least one carton size."
        )
    for k, group in enumerate(cartons, 1):
        values = (group.cartons, group.length, group.width, group.height, group.weight_kg)
        if any(v is None or v <= 0 for v in values):
            raise ShipmentError(
                f"{label}, carton size {k}: enter the number of cartons, all three dimensions and the "
                "weight per carton (each above 0)."
            )


def check_legs(order: PurchaseOrder, legs: Sequence[LegInput], exclude_id: int | None = None, locked: Mapping[int, int] | None = None) -> None:
    """At least one leg, each with units; across all legs a SKU can't ship more than is
    left on the order. `locked`: units already on received legs (they can't change)."""
    if not legs and not locked:
        raise ShipmentError("Add at least one destination.")
    if len(legs) > MAX_LEGS:
        raise ShipmentError(f"A shipment can have up to {MAX_LEGS} destinations.")
    remaining = remaining_by_sku(order, exclude_id)
    names = {line.sku_id: line.sku.seller_sku for line in order.lines}
    totals: dict[int, int] = defaultdict(int, locked or {})
    for n, leg in enumerate(legs, 1):
        if leg.destination not in SHIPMENT_DESTINATIONS:
            raise ShipmentError(f"Destination {n}: choose Amazon UK, Amazon FR or Private UK.")
        if not any(units > 0 for units in leg.contents.values()):
            raise ShipmentError(
                f"Destination {n} ({SHIPMENT_DESTINATIONS[leg.destination]}): add at least one unit, or remove this destination."
            )
        for sku_id, units in leg.contents.items():
            if units < 0:
                raise ShipmentError("Units can't be negative.")
            if sku_id not in remaining:
                raise ShipmentError("That SKU isn't on this order.")
            totals[sku_id] += units
        if len(leg.cartons) > MAX_CARTON_GROUPS:
            raise ShipmentError(f"Destination {n}: up to {MAX_CARTON_GROUPS} carton sizes.")
        check_cartons(leg.cartons, f"Destination {n} ({SHIPMENT_DESTINATIONS[leg.destination]})")
    for sku_id, units in totals.items():
        if units > remaining.get(sku_id, 0):
            raise ShipmentError(
                f"{names.get(sku_id, 'A SKU')}: {units:,} units across the destinations is more than "
                f"the {remaining.get(sku_id, 0):,} left to ship on this order."
            )


def apply_legs(shipment: Shipment, order: PurchaseOrder, legs: Sequence[LegInput]) -> None:
    """Write the posted legs onto the shipment: existing legs (by id) are updated, new ones
    added, and legs no longer posted removed. Received legs are never touched."""
    existing = {leg.id: leg for leg in shipment.legs if leg.id is not None}
    keep: set[int] = {leg.id for leg in shipment.legs if leg.status == "received"}
    sku_order = [line.sku_id for line in order.lines]
    position = 0
    for leg_input in legs:
        leg = existing.get(leg_input.leg_id) if leg_input.leg_id else None
        if leg is not None and leg.status == "received":
            continue
        if leg is None:
            leg = ShipmentLeg(status="booked")
            shipment.legs.append(leg)
        else:
            keep.add(leg.id)
        if leg_input.fba_shipment_id != leg.fba_shipment_id:
            leg.amazon_status = None  # a different FBA shipment: check it again
            leg.amazon_checked_at = None
        leg.position = position
        position += 1
        leg.destination = leg_input.destination
        leg.address = leg_input.address
        leg.fc_code = leg_input.fc_code
        leg.fba_shipment_id = leg_input.fba_shipment_id
        leg.courier = leg_input.courier
        leg.eta = leg_input.eta or shipment.eta
        leg.lines.clear()
        line_position = 0
        seen: set[int] = set()
        for sku_id in sku_order:  # keep the order's SKU order
            if sku_id in seen:
                continue
            seen.add(sku_id)
            units = leg_input.contents.get(sku_id, 0)
            if units:
                leg.lines.append(ShipmentLine(position=line_position, sku_id=sku_id, units=units, shipment=shipment))
                line_position += 1
        leg.cartons.clear()
        leg.cartons.extend(
            ShipmentCartonGroup(
                position=i, cartons=c.cartons, length_cm=c.length, width_cm=c.width, height_cm=c.height, weight_kg=c.weight_kg
            )
            for i, c in enumerate(leg_input.cartons)
        )
        leg.tracking.clear()
        leg.tracking.extend(ShipmentTracking(position=i, number=n) for i, n in enumerate(leg_input.tracking))
        if leg.id is not None:
            keep.add(leg.id)
    for leg in list(shipment.legs):
        if leg.id is not None and leg.id not in keep:
            shipment.legs.remove(leg)
    refresh_status(shipment)


# ---------------------------------------------------------------- statuses


STATUS_RANK = {status: i for i, status in enumerate(LEG_STATUSES)}


def refresh_status(shipment: Shipment) -> None:
    """The shipment's status is the earliest of its legs' (Cancelled stays Cancelled)."""
    if shipment.status == "cancelled" or not shipment.legs:
        return
    shipment.status = min((leg.status for leg in shipment.legs), key=lambda s: STATUS_RANK.get(s, 0))


def set_leg_status(leg: ShipmentLeg, status: str, user: User | None) -> bool:
    """Booked / In transit / Delivered by hand (Received comes from receive_leg)."""
    if status not in LEG_STATUSES:
        raise ShipmentError("Choose a status.")
    if leg.status == "received":
        raise ShipmentError("This destination has been received, so its status can't change.")
    if status == leg.status:
        return False
    shipment = leg.shipment
    old_overall = shipment.status
    log(shipment.order, "shipment",
        f"{shipment.shipment_number} {leg.destination_label}: {leg.status_label} → {LEG_STATUSES[status]}",
        user, shipment=shipment)
    leg.status = status
    refresh_status(shipment)
    if shipment.status != old_overall:
        log(shipment.order, "status", f"{shipment.shipment_number}: {SHIPMENT_STATUSES[old_overall]} → {SHIPMENT_STATUSES[shipment.status]}", user,
            shipment=shipment, from_status=old_overall, to_status=shipment.status)
    return True


def cancel_shipment(shipment: Shipment, user: User | None) -> None:
    if shipment.status == "cancelled":
        return
    if any(leg.status == "received" for leg in shipment.legs):
        raise ShipmentError("Part of this shipment has been received, so it can't be cancelled.")
    log(shipment.order, "status", f"{shipment.shipment_number}: {SHIPMENT_STATUSES[shipment.status]} → Cancelled", user,
        shipment=shipment, from_status=shipment.status, to_status="cancelled")
    shipment.status = "cancelled"
    sync_order_shipped(shipment.order)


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
    """Every unit is on a shipment and every leg of every (non-cancelled) shipment is
    received: the order page then suggests marking the order completed. Statuses never
    change by themselves (PLAN.md section 9)."""
    active = _active_shipments(order)
    return (
        bool(active)
        and order.remaining_units == 0
        and all(leg.status == "received" for s in active for leg in s.legs)
    )


def receive_leg(session: Session, leg: ShipmentLeg, received: Mapping[int, int], user: User | None) -> list[str]:
    """Mark one destination received with these units per line (line id -> units). Units for
    Private UK go into storage. Returns warnings about any shortfall."""
    shipment = leg.shipment
    if shipment.status == "cancelled":
        raise ShipmentError("This shipment is cancelled.")
    if leg.status == "received":
        raise ShipmentError(f"{leg.destination_label} has already been received.")
    shortfalls = []
    for line in leg.lines:
        units = received.get(line.id)
        if units is None:
            raise ShipmentError(f"Enter the units received for {line.sku.seller_sku}.")
        if units < 0 or units > 10_000_000:
            raise ShipmentError(f"{line.sku.seller_sku}: enter a number of units from 0 up.")
        line.received_units = units
        if units < line.units:
            shortfalls.append(f"{line.sku.seller_sku}: {line.units - units:,} short")
        if leg.destination == "private_uk" and units > 0:
            session.add(
                StorageMovement(
                    sku_id=line.sku_id,
                    type="received",
                    quantity=units,
                    shipment_id=shipment.id,
                    created_by=user.id if user else None,
                    note=f"Received from {shipment.shipment_number} ({leg.destination_label})",
                )
            )
    received_total = sum(line.received_units or 0 for line in leg.lines)
    message = f"{shipment.shipment_number} {leg.destination_label} received: {received_total:,} of {leg.total_units:,} units"
    if shortfalls:
        message += " (" + "; ".join(shortfalls) + ")"
    if leg.destination == "private_uk":
        message += ", added to storage"
    old_overall = shipment.status
    log(shipment.order, "shipment", message, user, shipment=shipment)
    leg.status = "received"
    leg.received_at = datetime.now(UTC)
    refresh_status(shipment)
    if shipment.status != old_overall:
        log(shipment.order, "status", f"{shipment.shipment_number}: {SHIPMENT_STATUSES[old_overall]} → {SHIPMENT_STATUSES[shipment.status]}", user,
            shipment=shipment, from_status=old_overall, to_status=shipment.status)
    sync_order_shipped(shipment.order)
    return shortfalls


# ---------------------------------------------------------------- Stock tab figures


def _test_order_ids():
    """Orders a super admin moved on with "Override for testing": left out of every figure."""
    return select(PurchaseOrder.id).where(PurchaseOrder.is_test.is_(True))


def _off_the_way_order_ids():
    """Orders whose shipments aren't on their way any more: test orders, and completed ones (a
    "Complete with shortfall" can leave legs never received; those units aren't coming)."""
    return select(PurchaseOrder.id).where(or_(PurchaseOrder.is_test.is_(True), PurchaseOrder.status == "completed"))



def transit_units(session: Session, sku_ids: Sequence[int]) -> dict[int, int]:
    """sku_id -> units on legs not yet received (of shipments not cancelled), except Amazon
    legs that Amazon already counts as inbound (they're in the Inbound figure instead)."""
    totals: dict[int, int] = dict.fromkeys(sku_ids, 0)
    if not sku_ids:
        return totals
    rows = session.execute(
        select(
            ShipmentLine.sku_id, ShipmentLine.units, ShipmentLeg.destination,
            ShipmentLeg.fba_shipment_id, ShipmentLeg.amazon_status,
        )
        .join(ShipmentLeg, ShipmentLeg.id == ShipmentLine.leg_id)
        .join(Shipment, Shipment.id == ShipmentLeg.shipment_id)
        .where(
            ShipmentLine.sku_id.in_(sku_ids),
            ShipmentLeg.status.in_(TRANSIT_STATUSES),
            Shipment.status != "cancelled",
            Shipment.order_id.not_in(_off_the_way_order_ids()),
        )
    )
    for sku_id, units, destination, fba_id, amazon_status in rows:
        if destination in AMAZON_DESTINATIONS and fba_id and amazon_status in AMAZON_INBOUND_STATUSES:
            continue
        totals[sku_id] += units
    # DDP orders have no shipments: once Ready for shipment, their units are on the way, less
    # those on delivery destinations already received or that Amazon already counts as
    # inbound (the same as shipment legs). Units on no destination still count, so nothing
    # drops out of the pipeline.
    ddp_left: dict[tuple[int, int], int] = defaultdict(int)  # (order id, sku id) -> units
    ready_ddp = (
        PurchaseOrder.status == "ready_for_shipment", PurchaseOrder.incoterm == "DDP", PurchaseOrder.is_test.is_(False)
    )
    for order_id, sku_id, units in session.execute(
        select(PurchaseOrderLine.order_id, PurchaseOrderLine.sku_id, PurchaseOrderLine.units)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
        .where(PurchaseOrderLine.sku_id.in_(sku_ids), *ready_ddp)
    ):
        ddp_left[(order_id, sku_id)] += units
    for order_id, sku_id, units, destination, fba_id, amazon_status, received_at in session.execute(
        select(
            DdpDestination.order_id, DdpDestinationLine.sku_id, DdpDestinationLine.units, DdpDestination.destination,
            DdpDestination.fba_shipment_id, DdpDestination.amazon_status, DdpDestination.received_at,
        )
        .join(DdpDestination, DdpDestination.id == DdpDestinationLine.destination_id)
        .join(PurchaseOrder, PurchaseOrder.id == DdpDestination.order_id)
        .where(DdpDestinationLine.sku_id.in_(sku_ids), *ready_ddp)
    ):
        amazon_counts_it = destination in AMAZON_DESTINATIONS and fba_id and amazon_status in AMAZON_INBOUND_STATUSES
        if received_at is not None or amazon_counts_it:
            ddp_left[(order_id, sku_id)] -= units
    for (_, sku_id), units in ddp_left.items():
        totals[sku_id] += max(units, 0)
    return totals


def missing_fba_ids(session: Session, sku_ids: Sequence[int]) -> dict[int, list[str]]:
    """sku_id -> numbers of shipments with an Amazon leg on the way but no FBA shipment ID."""
    found: dict[int, list[str]] = defaultdict(list)
    if not sku_ids:
        return found
    rows = session.execute(
        select(ShipmentLine.sku_id, Shipment.shipment_number)
        .join(ShipmentLeg, ShipmentLeg.id == ShipmentLine.leg_id)
        .join(Shipment, Shipment.id == ShipmentLeg.shipment_id)
        .where(
            ShipmentLine.sku_id.in_(sku_ids),
            ShipmentLeg.status.in_(TRANSIT_STATUSES),
            Shipment.status != "cancelled",
            Shipment.order_id.not_in(_off_the_way_order_ids()),
            ShipmentLeg.destination.in_(AMAZON_DESTINATIONS),
            ShipmentLeg.fba_shipment_id.is_(None),
        )
        .order_by(Shipment.id)
    )
    for sku_id, number in rows:
        if number not in found[sku_id]:
            found[sku_id].append(number)
    # DDP orders: Amazon delivery destinations not yet received without an FBA ID.
    for sku_id, number in session.execute(
        select(DdpDestinationLine.sku_id, PurchaseOrder.po_number)
        .join(DdpDestination, DdpDestination.id == DdpDestinationLine.destination_id)
        .join(PurchaseOrder, PurchaseOrder.id == DdpDestination.order_id)
        .where(
            DdpDestinationLine.sku_id.in_(sku_ids),
            PurchaseOrder.status.in_(("in_production", "ready_for_shipment")),
            PurchaseOrder.is_test.is_(False),
            DdpDestination.destination.in_(AMAZON_DESTINATIONS),
            DdpDestination.fba_shipment_id.is_(None),
            DdpDestination.received_at.is_(None),
        )
        .order_by(PurchaseOrder.id)
    ):
        if number not in found[sku_id]:
            found[sku_id].append(number)
    return found


def storage_units(session: Session, sku_ids: Sequence[int]) -> dict[int, int]:
    """sku_id -> units in the storage unit: the latest count, plus every movement after it."""
    totals: dict[int, int] = dict.fromkeys(sku_ids, 0)
    if not sku_ids:
        return totals
    test_orders = _test_order_ids()
    rows = session.execute(
        select(StorageMovement.sku_id, StorageMovement.type, StorageMovement.quantity)
        .where(
            StorageMovement.sku_id.in_(sku_ids),
            # Units received on test orders (or their shipments) don't count.
            or_(StorageMovement.order_id.is_(None), StorageMovement.order_id.not_in(test_orders)),
            or_(
                StorageMovement.shipment_id.is_(None),
                StorageMovement.shipment_id.not_in(select(Shipment.id).where(Shipment.order_id.in_(test_orders))),
            ),
        )
        .order_by(StorageMovement.created_at, StorageMovement.id)
    )
    for sku_id, kind, quantity in rows:
        totals[sku_id] = quantity if kind == "count" else totals[sku_id] + quantity
    return {sku_id: max(units, 0) for sku_id, units in totals.items()}


def shipments_for_sku(session: Session, sku_id: int) -> list[tuple[Shipment, int]]:
    """(shipment, units of this SKU on its legs not yet received), soonest ETA first."""
    rows = session.execute(
        select(Shipment, func.sum(ShipmentLine.units))
        .join(ShipmentLeg, ShipmentLeg.shipment_id == Shipment.id)
        .join(ShipmentLine, ShipmentLine.leg_id == ShipmentLeg.id)
        .where(
            ShipmentLine.sku_id == sku_id, ShipmentLeg.status.in_(TRANSIT_STATUSES), Shipment.status != "cancelled",
            Shipment.order_id.not_in(_off_the_way_order_ids()),
        )
        .group_by(Shipment.id)
        .order_by(Shipment.eta.is_(None), Shipment.eta, Shipment.id)
    ).all()
    return [(shipment, int(units)) for shipment, units in rows]


def destination_marketplace(destination: str) -> str | None:
    """amazon_uk -> UK, amazon_fr -> FR, private_uk -> None."""
    return {"amazon_uk": "UK", "amazon_fr": "FR"}.get(destination)


def known_address(session: Session, fc_code: str) -> str | None:
    """The address last used for this Amazon fulfilment centre, on a shipment leg or a DDP
    delivery destination, if any."""
    found = session.scalar(
        select(ShipmentLeg.address)
        .where(ShipmentLeg.fc_code == fc_code, ShipmentLeg.address.is_not(None), ShipmentLeg.address != "")
        .order_by(ShipmentLeg.id.desc())
        .limit(1)
    )
    return found or session.scalar(
        select(DdpDestination.address)
        .where(DdpDestination.fc_code == fc_code, DdpDestination.address.is_not(None), DdpDestination.address != "")
        .order_by(DdpDestination.id.desc())
        .limit(1)
    )


# ---------------------------------------------------------------- deleting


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


def _reverse_storage(session: Session, conditions: list, user: User | None, note: str) -> dict[int, int]:
    net = _net_storage(session, or_(*conditions))
    for sku_id, units in net.items():
        session.add(StorageMovement(
            sku_id=sku_id, type="adjust", quantity=-units, created_by=user.id if user else None, note=note,
        ))
    session.execute(
        update(StorageMovement).where(or_(*conditions)).values(order_id=None, shipment_id=None)
    )
    return net


def reverse_order_storage(session: Session, order: PurchaseOrder, user: User | None) -> dict[int, int]:
    """Before deleting an order: reverse every unit its received Private UK legs (and, for
    DDP, its received Private UK delivery destinations) added to storage, so stock stays correct. The reversing entries
    stay in the ledger; links to the deleted order and shipments are cleared.
    Returns sku_id -> units removed."""
    session.flush()
    conditions = [StorageMovement.order_id == order.id]
    shipment_ids = [s.id for s in order.shipments]
    if shipment_ids:
        conditions.append(StorageMovement.shipment_id.in_(shipment_ids))
    return _reverse_storage(session, conditions, user, f"Reversed: order {order.po_number} deleted")


def delete_shipment(session: Session, shipment: Shipment, user: User | None) -> dict[int, int]:
    """Super admins: delete a shipment. Units its received Private UK legs added to storage
    are reversed in the ledger; the order's shipped units are updated. Returns units removed."""
    session.flush()
    order = shipment.order
    net = _reverse_storage(
        session, [StorageMovement.shipment_id == shipment.id], user, f"Reversed: shipment {shipment.shipment_number} deleted"
    )
    message = f"Shipment {shipment.shipment_number} deleted ({shipment.total_units:,} units)"
    if net:
        message += f"; {sum(net.values()):,} units taken back out of storage"
    # Its own status entries stay on the order, but must not read as the order's status history.
    for entry in shipment.activity:
        if entry.kind == "status":
            entry.kind = "shipment"
    log(order, "shipment", message, user)
    # Delete it first, then reload the order's shipments (detaching it from the order would
    # try to save it without an order).
    session.delete(shipment)
    session.flush()
    session.expire(order, ["shipments"])
    sync_order_shipped(order)
    return net
