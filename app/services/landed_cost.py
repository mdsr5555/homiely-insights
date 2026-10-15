"""Landed unit cost per SKU, destination and shipment (Products -> Product cost), worked out
read-only from what orders and shipments already hold. USD throughout; the final figure is
rounded to the cent only at the end.

For one SKU in one destination of a shipment:

  inventory cost        = units × the SKU's unit price on the order
  manufacturer commission = inventory cost × the order's platform fee, when it's a %
  manufacturer misc     = (labelling fee + a fixed platform fee + sample cost) ÷ all the order's
                          units × these units
  supplier -> forwarder = the shipment's pickup fee ÷ the shipment's units × these units
  forwarder -> destination = the destination's freight (chargeable weight × rate per kg, or its
                          agreed weight × rate) × this SKU's share of its chargeable weight
  shipping commission   = the shipment's platform fee: a % of the destination's freight (or of
                          freight + pickup), or a fixed fee split by units, × the same share
  destination misc      = the destination's miscellaneous charges × the same share

  unit manufacturing cost = (inventory + manufacturer commission + manufacturer misc) ÷ units
  unit shipping cost      = (forwarder -> destination + supplier -> forwarder + shipping
                             commission + destination misc) ÷ units
  total unit cost         = (unit manufacturing + unit shipping) × (1 + card fee %)

A SKU's share of a destination with several SKUs: its part of the destination's chargeable
weight, from the cartons (each carton type's chargeable weight = the higher of its gross and
volumetric weight; a mixed carton's split by the units inside). One SKU: all of it.

A row missing something (no rate per kg, no unit price, an order not in USD…) says what, and
has no total, rather than a wrong number.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import CompanyProfile, PurchaseOrder, Shipment, ShipmentLeg, Sku
from app.services import freight
from app.services.orders import plain_number

ZERO = Decimal("0")
CENT = Decimal("0.01")
DEFAULT_CARD_FEE = Decimal("3")


def card_fee(db: Session) -> Decimal:
    profile = db.get(CompanyProfile, 1)
    return Decimal(profile.card_fee_percent) if profile and profile.card_fee_percent is not None else DEFAULT_CARD_FEE


@dataclass
class Cost:
    """One SKU in one destination of one shipment, with every input (for the Breakdown)."""
    shipment: Shipment
    leg: ShipmentLeg
    order: PurchaseOrder
    sku: Sku
    units: int
    unit_price: Decimal | None = None
    inventory_cost: Decimal | None = None
    manufacturer_commission: Decimal = ZERO
    manufacturer_commission_percent: Decimal | None = None
    manufacturer_misc: Decimal = ZERO
    supplier_to_forwarder: Decimal = ZERO
    freight: Decimal | None = None  # forwarder -> destination, this SKU's share
    shipping_commission: Decimal = ZERO
    shipping_commission_percent: Decimal | None = None
    destination_misc: Decimal = ZERO
    share: Decimal = Decimal("1")  # of the destination's chargeable weight
    gross_kg: Decimal = ZERO  # the destination's
    volumetric_kg: Decimal = ZERO
    chargeable_kg: Decimal = ZERO
    rate_per_kg: Decimal | None = None
    cartons: list = field(default_factory=list)  # [(cartons, size text, kg per carton)]
    card_fee_percent: Decimal = DEFAULT_CARD_FEE
    missing: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing

    @property
    def unit_manufacturing(self) -> Decimal | None:
        if self.inventory_cost is None or not self.units:
            return None
        return (self.inventory_cost + self.manufacturer_commission + self.manufacturer_misc) / self.units

    @property
    def unit_shipping(self) -> Decimal | None:
        if self.freight is None or not self.units:
            return None
        return (self.freight + self.supplier_to_forwarder + self.shipping_commission + self.destination_misc) / self.units

    @property
    def total(self) -> Decimal | None:
        """The landed unit cost in USD, to the cent (None when an input is missing)."""
        if self.missing or self.unit_manufacturing is None or self.unit_shipping is None:
            return None
        return ((self.unit_manufacturing + self.unit_shipping) * (1 + self.card_fee_percent / 100)).quantize(CENT, rounding=ROUND_HALF_UP)

    @property
    def usd_to_gbp(self) -> Decimal | None:
        return Decimal(self.shipment.usd_to_gbp) if self.shipment.usd_to_gbp else None

    @property
    def total_gbp(self) -> Decimal | None:
        if self.total is None or self.usd_to_gbp is None:
            return None
        return (self.total * self.usd_to_gbp).quantize(CENT, rounding=ROUND_HALF_UP)

    @property
    def day(self) -> date | None:
        return self.shipment.created_at.date() if self.shipment.created_at else None

    @property
    def key(self) -> tuple:
        return (self.sku.id, self.leg.destination)


def _chargeable_by_sku(leg: ShipmentLeg, divisor: Decimal) -> dict[int, Decimal] | None:
    """Each SKU's part of the destination's chargeable weight, from its cartons (None: can't tell)."""
    found: dict[int, Decimal] = defaultdict(lambda: ZERO)
    if leg.contents:
        for content in leg.contents:
            t = content.carton_type
            volumetric = Decimal(t.length_cm) * Decimal(t.width_cm) * Decimal(t.height_cm) / divisor
            per_carton = max(Decimal(t.weight_kg), volumetric) * content.cartons
            inside = sum(n for _, n in t.per_carton) or 1
            for sku, n in t.per_carton:
                found[sku.id] += per_carton * n / inside
        return dict(found)
    skus = {line.sku_id for line in leg.lines}
    if len(skus) == 1:
        return {skus.pop(): Decimal("1")}
    return None


def shipment_costs(shipment: Shipment, fee_percent: Decimal = DEFAULT_CARD_FEE) -> list[Cost]:
    """Every SKU in every destination of a shipment, with its landed unit cost."""
    order = shipment.order
    found: list[Cost] = []
    summary = freight.summary(shipment)
    leg_costs = {leg.id if leg.id is not None else id(leg): cost for leg, cost in summary["legs"]}
    shipment_units = sum(line.units for leg in shipment.legs for line in leg.lines) or 0
    order_units = sum(line.units for line in order.lines) or 0
    prices: dict[int, list] = defaultdict(lambda: [ZERO, 0])
    for line in order.lines:
        if line.unit_price is not None:
            prices[line.sku_id][0] += Decimal(line.unit_price) * line.units
            prices[line.sku_id][1] += line.units
    platform_percent = Decimal(order.platform_fee or 0) if order.platform_fee_type == "percent" else None
    manufacturer_misc = Decimal(order.labelling_fee_amount or 0) + Decimal(order.sample_cost or 0) + (
        Decimal(order.platform_fee or 0) if order.platform_fee_type != "percent" else ZERO)
    pickup = summary["pickup"] or ZERO
    ship_fee_type, ship_fee = shipment.platform_fee_type or "none", Decimal(shipment.platform_fee_value or 0)
    for leg in shipment.legs:
        cost = leg_costs.get(leg.id if leg.id is not None else id(leg))
        divisor = Decimal(leg.volumetric_divisor or 6000)
        weights = _chargeable_by_sku(leg, divisor)
        leg_units = sum(line.units for line in leg.lines)
        by_sku: dict[int, int] = defaultdict(int)
        sku_of = {}
        for line in leg.lines:
            by_sku[line.sku_id] += line.units
            sku_of[line.sku_id] = line.sku
        total_weight = sum((weights or {}).values(), ZERO)
        for sku_id, units in by_sku.items():
            c = Cost(shipment, leg, order, sku_of[sku_id], units, card_fee_percent=fee_percent)
            if order.currency != "USD":
                c.missing.append(f"order in {order.currency or 'no currency'} (USD only)")
            total_price, priced_units = prices.get(sku_id, [ZERO, 0])
            if priced_units:
                c.unit_price = total_price / priced_units
                c.inventory_cost = c.unit_price * units
            else:
                c.missing.append("unit price")
            if platform_percent is not None and c.inventory_cost is not None:
                c.manufacturer_commission_percent = platform_percent
                c.manufacturer_commission = c.inventory_cost * platform_percent / 100
            c.manufacturer_misc = manufacturer_misc * units / order_units if order_units else ZERO
            c.supplier_to_forwarder = pickup * units / shipment_units if shipment_units else ZERO
            if weights is None or total_weight <= 0:
                c.missing.append("packing list (several SKUs in its cartons)")
                c.share = Decimal(units) / leg_units if leg_units else ZERO
            else:
                c.share = weights.get(sku_id, ZERO) / total_weight
            c.rate_per_kg = Decimal(leg.rate_per_kg) if leg.rate_per_kg is not None else None
            if cost is not None:
                c.gross_kg, c.volumetric_kg, c.chargeable_kg = cost.gross, cost.volumetric, cost.chargeable
            if cost is None or cost.cost is None:
                c.missing.append("rate/kg" if leg.rate_per_kg is None else "carton sizes and weights")
            else:
                c.freight = cost.cost * c.share
                if ship_fee_type == "percent":
                    c.shipping_commission_percent = ship_fee
                    base = cost.cost + (pickup * leg_units / shipment_units if shipment.platform_fee_base != "freight" and shipment_units else ZERO)
                    c.shipping_commission = base * ship_fee / 100 * c.share
                elif ship_fee_type == "fixed" and shipment_units:
                    c.shipping_commission = ship_fee * units / shipment_units
            c.destination_misc = Decimal(leg.misc_amount or 0) * c.share
            c.cartons = [(g.cartons, "×".join(plain_number(v) for v in (g.length_cm, g.width_cm, g.height_cm)),
                          g.weight_kg) for g in leg.cartons]
            found.append(c)
    return found


def all_costs(db: Session) -> list[Cost]:
    """Every shipment's landed costs (cancelled ones left out), newest first."""
    fee = card_fee(db)
    shipments = db.scalars(select(Shipment).where(Shipment.status != "cancelled").options(
        selectinload(Shipment.legs), selectinload(Shipment.order).selectinload(PurchaseOrder.lines)))
    rows = [c for s in shipments for c in shipment_costs(s, fee)]
    return sorted(rows, key=lambda c: (c.shipment.created_at, c.shipment.id), reverse=True)


def latest(rows: list[Cost]) -> list[Cost]:
    """The newest cost for each SKU and destination (rows newest first)."""
    seen, found = set(), []
    for c in rows:
        if c.key not in seen:
            seen.add(c.key)
            found.append(c)
    return found


# ---------------------------------------------------------------- Profit & Loss

MARKETPLACE_DESTINATION = {"UK": "amazon_uk", "FR": "amazon_fr"}


@dataclass(frozen=True)
class LandedEntry:
    """A landed cost as Profit & Loss uses it (like a ProductCost row)."""
    unit_cost_gbp: Decimal
    effective_from: date
    notes: str
    created_by: str = "Landed cost"


class WithLanded:
    """The product costs, falling back to landed costs: a manual cost always wins when there's
    one for the day; otherwise the master product's landed cost for the marketplace's Amazon
    destination, the newest effective from its shipment date on or before the day (in GBP at
    the shipment's rate)."""

    def __init__(self, book, entries: dict[int, list[LandedEntry]]):
        self.book, self.entries = book, entries

    def entry(self, variant_id, day):
        manual = self.book.entry(variant_id, day)
        if manual is not None:
            return manual
        options = [e for e in self.entries.get(variant_id or -1, []) if e.effective_from <= day]
        return options[-1] if options else None

    def cost(self, variant_id, day):
        found = self.entry(variant_id, day)
        return found.unit_cost_gbp if found else None

    def history(self, variant_id):
        return self.book.history(variant_id)


def with_landed(db: Session, book, marketplace: str):
    """`book` with landed costs added, when that's switched on (CompanyProfile.landed_costs_in_pnl)."""
    profile = db.get(CompanyProfile, 1)
    if not (profile and profile.landed_costs_in_pnl):
        return book
    destination = MARKETPLACE_DESTINATION.get(marketplace)
    entries: dict[int, list[LandedEntry]] = defaultdict(list)
    for c in all_costs(db):
        variant_id = c.sku.master_variant_id
        if c.leg.destination != destination or c.total_gbp is None or not variant_id or c.day is None:
            continue
        entries[variant_id].append(LandedEntry(c.total_gbp, c.day, f"Landed: {c.shipment.shipment_number} → {c.leg.destination_label}"))
    for variant_id in entries:
        entries[variant_id].sort(key=lambda e: e.effective_from)
    return WithLanded(book, dict(entries))
