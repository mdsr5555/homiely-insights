"""Landed unit cost per SKU, destination and shipment (Products -> Product cost), worked out
read-only from what orders and shipments already hold. USD throughout; the final figure is
rounded to the cent only at the end.

For one SKU in one destination of a shipment:

  inventory cost        = units × the SKU's unit price on the order
  manufacturer commission = inventory cost × the order's platform fee, when it's a %
  manufacturer misc     = (labelling fee + a fixed platform fee + sample cost) ÷ all the order's
                          units × these units
  order misc charges    = the order's miscellaneous charges (Payments) ÷ all its units × these
                          units; the order's VAT is left out (reclaimable), shown in the Breakdown
  supplier -> forwarder = the shipment's pickup fee ÷ the shipment's units × these units
  forwarder -> destination = the destination's freight (chargeable weight × rate per kg, or its
                          agreed weight × rate) × this SKU's share of its chargeable weight
  shipping commission   = the shipment's platform fee: a % of the destination's freight (or of
                          freight + pickup), or a fixed fee split by units, × the same share
  destination misc      = the destination's miscellaneous charges × the same share

  unit manufacturing cost = (inventory + manufacturer commission + manufacturer misc + order misc
                             charges) ÷ units
  unit shipping cost      = (forwarder -> destination + supplier -> forwarder + shipping
                             commission + destination misc) ÷ units
  total unit cost         = (unit manufacturing + unit shipping) × (1 + card fee %), the card
                            processing fee being a fixed 3% for suppliers outside the United
                            Kingdom (paid by card on Alibaba); UK suppliers have none

A SKU's share of a destination with several SKUs: its part of the destination's chargeable
weight, from the cartons (each carton type's chargeable weight = the higher of its gross and
volumetric weight; a mixed carton's split by the units inside). One SKU: all of it.

DDP orders (no shipments: the supplier delivers, delivery included in its price): one row per
SKU and delivery destination, unit shipping cost 0, so
  total unit cost = (inventory + commission + manufacturer misc + order misc charges) ÷ units
                    × (1 + card fee %)
with the destination's cartons, gross, volumetric and chargeable weight and CBM shown for
reference; it says it's incomplete until the order's carton details are in.

A row missing something (no rate per kg, no unit price, an order not in USD…) says what, and
has no total, rather than a wrong number.

Every figure is in the order's currency (USD, GBP or CNY). Freight, pickup and the forwarder's
fees are in USD: for an order in another currency they're converted at the ECB rate on the
shipment's date (missing that rate, the row says so). The page shows the cost in the order's
currency with the other one underneath at today's ECB rate (GBP orders: ≈ $; others: ≈ £; display
only); Profit & Loss converts to GBP at the ECB rate on the shipment's date. The worker fetches the
rates daily (worker/finance_jobs.sync_usd_rates).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.amazon_finance_models import AmazonFxRate
from app.models import SHIPMENT_DESTINATIONS, CompanyProfile, DdpDestination, PurchaseOrder, Shipment, ShipmentLeg, Sku
from app.services import freight
from app.services.orders import plain_number

ZERO = Decimal("0")
CENT = Decimal("0.01")
CARD_FEE_PERCENT = Decimal("3")  # the card processing fee, on the whole unit cost (not for UK suppliers)
NO_CARD_FEE_COUNTRIES = ("United Kingdom",)  # suppliers paid by bank transfer, not by card on Alibaba
SYMBOLS = {"USD": "$", "GBP": "£", "CNY": "¥"}
TODAY_RATE_DAYS = 7  # "today's rate": the newest ECB rate, if it's from the last week


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Rate:
    """USD -> GBP (ECB reference rate) and the day it's for."""
    usd_to_gbp: Decimal
    day: date

    def gbp(self, usd: Decimal) -> Decimal:
        return cents(usd * self.usd_to_gbp)


class Rates:
    """The stored ECB rates to GBP: USD (by_day), and any other currency loaded (others)."""

    def __init__(self, by_day: dict[date, Decimal], others: dict[str, dict[date, Decimal]] | None = None):
        self.by_day = by_day
        self.others = others or {}

    @classmethod
    def load(cls, db: Session, since: date | None = None, currencies=("USD",)) -> "Rates":
        query = select(AmazonFxRate).where(AmazonFxRate.currency.in_(currencies))
        if since is not None:
            query = query.where(AmazonFxRate.date >= since)
        found: dict[str, dict[date, Decimal]] = defaultdict(dict)
        for r in db.scalars(query):
            found[r.currency][r.date] = Decimal(r.rate_to_gbp)
        usd = found.pop("USD", {})
        return cls(usd, dict(found))

    def to_gbp(self, currency: str, day: date, within: int = 10) -> tuple[Decimal, date] | None:
        """1 unit of `currency` in GBP on `day` (or the working day before), with that day."""
        if currency == "GBP":
            return Decimal("1"), day
        table = self.by_day if currency == "USD" else self.others.get(currency, {})
        for back in range(within + 1):
            candidate = day - timedelta(days=back)
            if candidate in table:
                return table[candidate], candidate
        return None

    def convert(self, amount: Decimal, from_currency: str, to_currency: str, day: date, within: int = 10) -> Decimal | None:
        """`amount` in another currency at the ECB rates on `day` (via GBP); None without a rate."""
        if from_currency == to_currency:
            return amount
        a, b = self.to_gbp(from_currency, day, within), self.to_gbp(to_currency, day, within)
        return amount * a[0] / b[0] if a and b else None

    def on(self, day: date, within: int = 10) -> Rate | None:
        """The rate for a day, or the latest working day before it (weekends, holidays)."""
        for back in range(within + 1):
            candidate = day - timedelta(days=back)
            if candidate in self.by_day:
                return Rate(self.by_day[candidate], candidate)
        return None


def today_rate(db: Session, today: date | None = None) -> Rate | None:
    """Today's rate for showing GBP (display only): the newest from the last week, or None (USD only)."""
    today = today or date.today()
    return Rates.load(db, since=today - timedelta(days=TODAY_RATE_DAYS)).on(today, TODAY_RATE_DAYS)


@dataclass
class TodayFx:
    """The other currency under a cost, at today's ECB rate (display only): ≈ $ under a GBP
    cost, ≈ £ under any other."""
    rates: Rates
    today: date

    @classmethod
    def load(cls, db: Session, today: date | None = None) -> "TodayFx":
        today = today or date.today()
        return cls(Rates.load(db, since=today - timedelta(days=TODAY_RATE_DAYS), currencies=("USD", "CNY")), today)

    def pair(self, currency: str | None, value: Decimal | None) -> tuple[str, str]:
        """An amount as USD and GBP (the page's two columns): the order's own currency as it is,
        the other at today's ECB rate ("–" without a rate)."""
        if value is None:
            return "–", "–"
        found = []
        for target in ("USD", "GBP"):
            amount = Decimal(value) if (currency or "USD") == target else self.rates.convert(
                Decimal(value), currency or "USD", target, self.today, TODAY_RATE_DAYS)
            found.append(money(target, amount) if amount is not None else "–")
        return found[0], found[1]

    def other(self, currency: str | None, value: Decimal | None) -> str:
        if value is None:
            return ""
        target = "USD" if currency == "GBP" else "GBP"
        found = self.rates.convert(Decimal(value), currency or "USD", target, self.today, TODAY_RATE_DAYS)
        return f"≈ {SYMBOLS[target]}{cents(found):,.2f}" if found is not None else ""


def money(currency: str | None, value: Decimal | None) -> str:
    """An amount in the cost's currency, to 2 decimals: "$6.45", "£4.20" (– when missing)."""
    if value is None:
        return "–"
    return f"{'−' if value < 0 else ''}{SYMBOLS.get(currency or 'USD', (currency or '') + ' ')}{abs(cents(Decimal(value))):,.2f}"


@dataclass
class Cost:
    """One SKU in one destination of one shipment (or of a DDP order: no shipment, the leg is
    its delivery destination), with every input (for the Breakdown)."""
    shipment: Shipment | None
    leg: "ShipmentLeg | DdpDestination"
    order: PurchaseOrder
    sku: Sku
    units: int
    unit_price: Decimal | None = None
    inventory_cost: Decimal | None = None
    manufacturer_commission: Decimal = ZERO
    manufacturer_commission_percent: Decimal | None = None
    manufacturer_misc: Decimal = ZERO
    order_misc: Decimal = ZERO  # the order's miscellaneous charges, this SKU's share (by units)
    vat: Decimal = ZERO  # the order's VAT, this SKU's share: reclaimable, not in the cost
    cbm: Decimal = ZERO  # the destination's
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
    card_fee_percent: Decimal = CARD_FEE_PERCENT
    missing: list[str] = field(default_factory=list)
    fx_note: str = ""  # a non-USD order: how its USD freight was converted

    @property
    def currency(self) -> str:
        """Every figure's currency: the order's."""
        return self.order.currency or "USD"

    @property
    def no_card_fee(self) -> bool:
        """A UK supplier: paid by bank transfer, no card processing fee."""
        return self.card_fee_percent == 0

    @property
    def ddp(self) -> bool:
        """A DDP order's delivery destination: delivery is in the supplier's price."""
        return self.shipment is None

    @property
    def complete(self) -> bool:
        return not self.missing

    @property
    def reference(self) -> str:
        """Where it came from: the shipment number, or the order's for DDP."""
        return self.shipment.shipment_number if self.shipment is not None else f"{self.order.po_number} (DDP)"

    @property
    def breakdown_key(self) -> str:
        return (f"s{self.shipment.id}" if self.shipment is not None else f"o{self.order.id}") + f"-{self.leg.id}-{self.sku.id}"

    @property
    def unit_manufacturing(self) -> Decimal | None:
        if self.inventory_cost is None or not self.units:
            return None
        return (self.inventory_cost + self.manufacturer_commission + self.manufacturer_misc + self.order_misc) / self.units

    @property
    def unit_shipping(self) -> Decimal | None:
        if self.freight is None or not self.units:
            return None
        return (self.freight + self.supplier_to_forwarder + self.shipping_commission + self.destination_misc) / self.units

    @property
    def card_fee(self) -> Decimal | None:
        """The card processing fee on one unit (full precision)."""
        if self.unit_manufacturing is None or self.unit_shipping is None:
            return None
        return (self.unit_manufacturing + self.unit_shipping) * self.card_fee_percent / 100

    @property
    def unit_vat(self) -> Decimal:
        """The order's VAT on one unit (its share by units): kept apart from the cost."""
        return self.vat / self.units if self.units else ZERO

    @property
    def total_inc_vat(self) -> Decimal | None:
        """The landed unit cost including the VAT paid to the supplier (UK suppliers charge it)."""
        if self.missing or self.unit_manufacturing is None or self.unit_shipping is None:
            return None
        return cents((self.unit_manufacturing + self.unit_shipping) * (1 + self.card_fee_percent / 100) + self.unit_vat)

    @property
    def total(self) -> Decimal | None:
        """The landed unit cost in USD, to the cent (None when an input is missing): worked out
        at full precision, rounded only here."""
        if self.missing or self.unit_manufacturing is None or self.unit_shipping is None:
            return None
        return cents((self.unit_manufacturing + self.unit_shipping) * (1 + self.card_fee_percent / 100))

    @property
    def day(self) -> date | None:
        """The shipment's date; for DDP the dispatch date, else the order date."""
        if self.shipment is None:
            return self.order.ddp_dispatch_date or self.order.order_date
        return self.shipment.created_at.date() if self.shipment.created_at else None

    @property
    def sort_key(self) -> tuple:
        when = self.shipment.created_at.date() if self.shipment is not None and self.shipment.created_at else (self.day or date.min)
        return (when, self.shipment.id if self.shipment is not None else 0, self.order.id)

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


def card_fee_for(order: PurchaseOrder, fee_percent: Decimal = CARD_FEE_PERCENT) -> Decimal:
    """The card processing fee % for an order: none for UK suppliers (country United Kingdom)."""
    supplier = order.supplier
    return ZERO if supplier is not None and (supplier.country or "") in NO_CARD_FEE_COUNTRIES else fee_percent


def _freight_in_order_currency(c: Cost, rates: "Rates | None") -> None:
    """An order not in USD: its share of the USD freight, pickup, forwarder fees and misc,
    converted at the ECB rate on the shipment's date (or the row says the rate is missing)."""
    if c.currency == "USD" or c.shipment is None:
        return
    day = c.day
    found = rates.to_gbp("USD", day) if rates and day else None
    to = rates.to_gbp(c.currency, day) if rates and day else None
    if not found or not to:
        c.missing.append(f"ECB rate USD → {c.currency}" + (f" for {day:%d/%m/%Y}" if day else ""))
        return
    factor = found[0] / to[0]
    for name in ("supplier_to_forwarder", "shipping_commission", "destination_misc"):
        setattr(c, name, getattr(c, name) * factor)
    if c.freight is not None:
        c.freight *= factor
    if c.rate_per_kg is not None:
        c.rate_per_kg *= factor
    c.fx_note = f"Freight in USD at {factor:.4f} {c.currency} (ECB, {min(found[1], to[1]):%d/%m/%Y})"


def shipment_costs(shipment: Shipment, fee_percent: Decimal = CARD_FEE_PERCENT, rates: "Rates | None" = None) -> list[Cost]:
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
    platform_percent, manufacturer_misc = _order_charges(order)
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
            c = Cost(shipment, leg, order, sku_of[sku_id], units, card_fee_percent=card_fee_for(order, fee_percent))
            if not order.currency:
                c.missing.append("the order's currency")
            total_price, priced_units = prices.get(sku_id, [ZERO, 0])
            if priced_units:
                c.unit_price = total_price / priced_units
                c.inventory_cost = c.unit_price * units
            else:
                c.missing.append("unit price")
            if platform_percent is not None and c.inventory_cost is not None:
                c.manufacturer_commission_percent = platform_percent
                c.manufacturer_commission = c.inventory_cost * platform_percent / 100
            _share_order_charges(c, order, manufacturer_misc, units, order_units)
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
            _freight_in_order_currency(c, rates)
            found.append(c)
    return found


def _order_charges(order: PurchaseOrder) -> tuple[Decimal | None, Decimal]:
    """The platform fee as a % (None when it's fixed) and the manufacturer misc: labelling fee,
    a fixed platform fee and the sample cost."""
    platform_percent = Decimal(order.platform_fee or 0) if order.platform_fee_type == "percent" else None
    manufacturer_misc = Decimal(order.labelling_fee_amount or 0) + Decimal(order.sample_cost or 0) + (
        Decimal(order.platform_fee or 0) if order.platform_fee_type != "percent" else ZERO)
    return platform_percent, manufacturer_misc


def _share_order_charges(c: Cost, order: PurchaseOrder, manufacturer_misc: Decimal, units: int, order_units: int) -> None:
    """This row's share of the order's manufacturer misc and misc charges (by units), and of its
    VAT by value: VAT is charged on each line's price, so a dearer product carries more of it."""
    share = Decimal(units) / order_units if order_units else ZERO
    c.manufacturer_misc = manufacturer_misc * share
    c.order_misc = Decimal(order.misc_amount or 0) * share
    goods = order.goods_total
    by_value = c.inventory_cost / goods if c.inventory_cost is not None and goods else share
    c.vat = Decimal(order.vat_amount or 0) * by_value


@dataclass
class UnplacedLine:
    sku_id: int
    units: int
    sku: Sku


class UnplacedDestination:
    """A DDP order with no delivery destination yet: its units, shown (Incomplete) until it has one."""
    destination = "unassigned"
    destination_label = "No delivery destination yet"
    contents: list = []
    lines: list = []

    def __init__(self, order: PurchaseOrder):
        self.id = f"none{order.id}"


def ddp_costs(order: PurchaseOrder, fee_percent: Decimal = CARD_FEE_PERCENT) -> list[Cost]:
    """Every SKU at every delivery destination of a DDP order: delivery is in the supplier's
    price (no shipping cost), with the destination's cartons and weights for reference."""
    from app.services.ddp import VOLUMETRIC_DIVISOR

    found: list[Cost] = []
    order_units = sum(line.units for line in order.lines) or 0
    prices: dict[int, list] = defaultdict(lambda: [ZERO, 0])
    for line in order.lines:
        if line.unit_price is not None:
            prices[line.sku_id][0] += Decimal(line.unit_price) * line.units
            prices[line.sku_id][1] += line.units
    platform_percent, manufacturer_misc = _order_charges(order)
    # Never missing from the page: an order with no delivery destination (with units) yet gets a
    # row per SKU of its own, Incomplete until it has one.
    placed: dict[int, int] = defaultdict(int)
    for d in order.ddp_destinations:
        for line in d.lines:
            placed[line.sku_id] += line.units
    unplaced: dict[int, int] = defaultdict(int)
    sku_by_id = {}
    for line in order.lines:
        unplaced[line.sku_id] += line.units
        sku_by_id[line.sku_id] = line.sku
    unplaced = {s: n - placed.get(s, 0) for s, n in unplaced.items() if n - placed.get(s, 0) > 0 and sku_by_id.get(s) is not None}
    pending = [UnplacedDestination(order)] if unplaced and not any(d.lines for d in order.ddp_destinations) else []
    for d in [*order.ddp_destinations, *pending]:
        by_sku: dict[int, int] = defaultdict(int)
        sku_of = {}
        lines = d.lines if not isinstance(d, UnplacedDestination) else [
            UnplacedLine(sku_id=s, units=n, sku=sku_by_id[s]) for s, n in unplaced.items()]
        for line in lines:
            by_sku[line.sku_id] += line.units
            sku_of[line.sku_id] = line.sku
        for sku_id, units in by_sku.items():
            c = Cost(None, d, order, sku_of[sku_id], units, card_fee_percent=card_fee_for(order, fee_percent), freight=ZERO)
            if not order.currency:
                c.missing.append("the order's currency")
            total_price, priced_units = prices.get(sku_id, [ZERO, 0])
            if priced_units:
                c.unit_price = total_price / priced_units
                c.inventory_cost = c.unit_price * units
            else:
                c.missing.append("unit price")
            if platform_percent is not None and c.inventory_cost is not None:
                c.manufacturer_commission_percent = platform_percent
                c.manufacturer_commission = c.inventory_cost * platform_percent / 100
            _share_order_charges(c, order, manufacturer_misc, units, order_units)
            if isinstance(d, UnplacedDestination):
                c.missing.append("delivery destinations (add where the supplier delivers)")
            elif d.contents:  # the carton details, for reference (delivery is in the price)
                c.gross_kg, c.volumetric_kg = d.gross_kg, d.volumetric_kg(VOLUMETRIC_DIVISOR)
                c.chargeable_kg, c.cbm = d.chargeable_kg(VOLUMETRIC_DIVISOR), d.cbm
                c.cartons = [(x.cartons, "×".join(plain_number(v) for v in (x.carton_type.length_cm, x.carton_type.width_cm, x.carton_type.height_cm)),
                              x.carton_type.weight_kg) for x in d.contents]
            else:
                c.missing.append("carton details")
            found.append(c)
    return found


def all_costs(db: Session) -> list[Cost]:
    """Every shipment's landed costs (cancelled ones left out) and every DDP order's, newest first."""
    shipments = db.scalars(select(Shipment).where(Shipment.status != "cancelled").options(
        selectinload(Shipment.legs), selectinload(Shipment.order).selectinload(PurchaseOrder.lines)))
    rates = Rates.load(db, currencies=("USD", "CNY"))  # freight for orders in another currency
    rows = [c for s in shipments for c in shipment_costs(s, rates=rates)]
    orders = db.scalars(select(PurchaseOrder).where(PurchaseOrder.incoterm == "DDP", PurchaseOrder.status != "finding_supplier",
                                                    PurchaseOrder.status != "cancelled")
                        .options(selectinload(PurchaseOrder.lines), selectinload(PurchaseOrder.ddp_destinations)))
    rows += [c for o in orders for c in ddp_costs(o)]
    return sorted(rows, key=lambda c: c.sort_key, reverse=True)


@dataclass
class DestinationRow:
    """One SKU at one destination: every cost, newest first."""
    destination: str
    label: str
    entries: list[Cost]

    @property
    def latest(self) -> Cost:
        return self.entries[0]

    @property
    def earlier(self) -> int:
        return len(self.entries) - 1

    @property
    def previous(self) -> Cost | None:
        """The newest cost from an earlier order (a later shipment of the same order isn't a
        new price)."""
        return next((c for c in self.entries[1:] if c.order.id != self.latest.order.id and c.total is not None
                     and c.currency == self.latest.currency), None)  # only like with like

    @property
    def change(self) -> Decimal | None:
        """The latest cost against the previous order's, in % (None: nothing to compare)."""
        before = self.previous
        if self.latest.total is None or before is None or not before.total:
            return None
        return (self.latest.total - before.total) / before.total * 100


@dataclass
class SkuGroup:
    sku: Sku  # the newest cost's: its picture and title head the group
    rows: list[DestinationRow]
    skus: list[Sku] = field(default_factory=list)  # every record with this SKU code

    @property
    def code(self) -> str:
        return self.sku.display_sku


def sku_code(sku: Sku) -> str:
    return (sku.display_sku or "").strip().upper()


def grouped(rows: list[Cost]) -> list[SkuGroup]:
    """One group per SKU code, with a row per destination (in the usual order) holding its
    history (rows newest first, as all_costs gives them). Grouped by the code, not the record:
    the same code can be on more than one record (an Amazon listing's SKU and the catalogue's
    own, from different orders, with different titles); they're one product here."""
    by_code: dict[str, dict[str, list[Cost]]] = defaultdict(lambda: defaultdict(list))
    skus: dict[str, list[Sku]] = defaultdict(list)
    for c in rows:
        code = sku_code(c.sku)
        if c.sku not in skus[code]:
            skus[code].append(c.sku)
        by_code[code][c.leg.destination].append(c)
    order = list(SHIPMENT_DESTINATIONS)
    groups = []
    for code, destinations in by_code.items():
        found = [DestinationRow(d, entries[0].leg.destination_label, entries)
                 for d, entries in sorted(destinations.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))]
        groups.append(SkuGroup(skus[code][0], found, skus[code]))
    return sorted(groups, key=lambda g: sku_code(g.sku))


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
    the ECB rate on the shipment's date)."""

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


def arrival(c: Cost) -> date | None:
    """The day this cost's stock arrived (None: still in production or on its way): its
    destination marked Delivered or Received; for DDP, the delivery received, else the order
    completed. A cost is only used for sales from then (eBay report product costs)."""
    from app.services.dates import local_date
    if c.shipment is not None:
        if c.leg.status not in ("delivered", "received"):
            return None
        when = c.leg.delivered_at or c.leg.received_at
        return local_date(when) if when else None
    when = getattr(c.leg, "received_at", None)
    if when is None and c.order.status == "completed":
        when = next((a.created_at for a in c.order.activity if a.to_status == "completed" and a.created_at), None)
    return local_date(when) if when else None


def to_gbp(rates: Rates, c: Cost, include_vat: bool = False) -> tuple[Decimal | None, str]:
    """A landed cost in GBP (a GBP order's as it is; others at the ECB rate on its date), and
    how, e.g. "USD 6.45 at 0.7954 (ECB 02/10/2026)". `include_vat`: the cost including the VAT
    paid to the supplier (the same when there was none)."""
    total = c.total_inc_vat if include_vat else c.total
    if total is None or c.day is None:
        return None, ""
    vat = " incl. VAT" if include_vat and c.unit_vat else ""
    if c.currency == "GBP":
        return total, f"GBP {total:,.2f}{vat}"
    found = rates.to_gbp(c.currency, c.day)
    if found is None:
        return None, ""
    return cents(total * found[0]), f"{c.currency} {total:,.2f}{vat} at {found[0]:.4f} (ECB {found[1]:%d/%m/%Y})"


def product_vat_rates(db: Session) -> dict[int, Decimal]:
    """Master product -> the VAT rate its latest order was charged (VAT ÷ goods, e.g. 0.20), for
    costs typed by hand: they're excluding VAT, and get this added when VAT is included. Products
    whose latest order had no VAT (e.g. Chinese suppliers) aren't listed (0). A product with no
    order at all (e.g. a bundle) takes the VAT % of its latest Missing product cost, if it has one."""
    from app.models import PurchaseOrderLine
    rows = db.execute(select(PurchaseOrderLine, PurchaseOrder).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
                      .where(PurchaseOrder.status.not_in(("finding_supplier", "cancelled")))
                      .order_by(PurchaseOrder.order_date, PurchaseOrder.id)).all()
    latest: dict[int, PurchaseOrder] = {}
    for line, order in rows:
        variant_id = line.master_variant_id or (line.sku.master_variant_id if line.sku else None)
        if variant_id:
            latest[variant_id] = order  # the newest wins
    found = {}
    for variant_id, order in latest.items():
        goods = order.goods_total
        if order.vat_enabled and goods:
            found[variant_id] = Decimal(order.vat_amount) / goods
    from app.models import ManualProductCost
    for variant_id, vat in db.execute(select(ManualProductCost.variant_id, ManualProductCost.vat_percent)
                                      .order_by(ManualProductCost.effective_from, ManualProductCost.id)):
        if variant_id in latest:
            continue  # its orders say
        if vat:
            found[variant_id] = Decimal(vat) / 100  # the newest wins
        else:
            found.pop(variant_id, None)
    return found


@dataclass(frozen=True)
class VatEntry:
    """A product cost (manual or landed) with the VAT paid to the supplier added."""
    unit_cost_gbp: Decimal
    effective_from: date
    notes: str
    created_by: str = "Product cost"


class WithVat:
    """Costs including the VAT paid to the supplier (Profit & Loss with VAT included): landed
    costs their own incl-VAT figure; manual ones (excluding VAT) plus the rate of the product's
    latest order, when it had VAT."""

    def __init__(self, book, rates: dict[int, Decimal], landed_inc: dict[int, list[LandedEntry]] | None = None):
        self.book, self.rates, self.landed_inc = book, rates, landed_inc

    def entry(self, variant_id, day):
        found = self.book.entry(variant_id, day)
        if found is None:
            return None
        inc = getattr(found, "unit_cost_inc", None)
        if inc is not None:  # a Missing product costs one: its own VAT %
            return VatEntry(inc, found.effective_from, found.notes, found.created_by or "Missing product costs")
        if isinstance(found, LandedEntry) and self.landed_inc is not None:
            options = [e for e in self.landed_inc.get(variant_id or -1, []) if e.effective_from <= day]
            return options[-1] if options else found
        rate = self.rates.get(variant_id or -1)
        if not rate:
            return found
        notes = getattr(found, "notes", "") or ""
        return VatEntry(cents(Decimal(found.unit_cost_gbp) * (1 + rate)), found.effective_from,
                        (notes + "; " if notes else "") + f"+ VAT {rate * 100:.0f}% (the latest order's)",
                        getattr(found, "created_by", "Product cost") or "Product cost")

    def cost(self, variant_id, day):
        found = self.entry(variant_id, day)
        return found.unit_cost_gbp if found else None

    def history(self, variant_id):
        return self.book.history(variant_id)


def with_landed(db: Session, book, marketplace: str, include_vat: bool = False):
    """`book` with landed costs added, when that's switched on (CompanyProfile.landed_costs_in_pnl),
    then the Missing product costs where there's still none.
    `include_vat`: every cost including the VAT paid to the supplier (WithVat)."""
    profile = db.get(CompanyProfile, 1)
    landed_on = bool(profile and profile.landed_costs_in_pnl)
    entries: dict[int, list[LandedEntry]] = defaultdict(list)
    entries_inc: dict[int, list[LandedEntry]] = defaultdict(list)
    if landed_on:
        destination = MARKETPLACE_DESTINATION.get(marketplace)
        rates = Rates.load(db, currencies=("USD", "CNY"))
        for c in all_costs(db):
            variant_id = c.sku.master_variant_id
            if c.leg.destination != destination or c.total is None or not variant_id or c.day is None:
                continue
            gbp, note = to_gbp(rates, c)
            if gbp is None:
                continue  # no ECB rate for that date (yet): left out rather than guessed
            entries[variant_id].append(LandedEntry(gbp, c.day, f"Landed: {c.reference} → {c.leg.destination_label}, {note}"))
            if include_vat:
                gbp_inc, note_inc = to_gbp(rates, c, include_vat=True)
                entries_inc[variant_id].append(LandedEntry(gbp_inc, c.day, f"Landed: {c.reference} → {c.leg.destination_label}, {note_inc}"))
        for found in (entries, entries_inc):
            for variant_id in found:
                found[variant_id].sort(key=lambda e: e.effective_from)
    costs = WithLanded(book, dict(entries)) if landed_on else book
    # Products with no automatic cost (e.g. bundles): Products -> Product cost -> Missing product costs.
    from app.services.missing_costs import ManualBook, WithMissing
    costs = WithMissing(costs, ManualBook.load(db))
    return WithVat(costs, product_vat_rates(db), dict(entries_inc)) if include_vat else costs
