"""Overview: the sales pulse per channel and the compliance checks (app/routes/overview.py).

- Sales pulse: Amazon UK, Amazon France and eBay sales of the last PULSE_DAYS days against the
  PULSE_DAYS before, with a small daily line; and all channels' units together.
- Compliance: things that should be filled in or fine, each a pass or a count of what isn't, with
  a link to fix it. Each person sees only the checks their role can act on.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DailySales, PurchaseOrder, Shipment, ShipmentLeg, ShipmentTracking, SyncRun
from app.services.accounts import can

PULSE_DAYS = 30
RECENT_ORDER_DAYS = 90  # completed orders checked for a balance payment date
FAILED_SYNC_DAYS = 3
SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}


# ---------------------------------------------------------------- sales pulse


@dataclass
class Pulse:
    key: str
    label: str
    symbol: str = "£"
    sales: Decimal = Decimal(0)
    before: Decimal = Decimal(0)
    units: int = 0
    units_before: int = 0
    daily: list = field(default_factory=list)  # PULSE_DAYS values, oldest first
    note: str | None = None  # e.g. not synced
    money: bool = True

    @property
    def change(self) -> int | None:
        now, then = (self.sales, self.before) if self.money else (self.units, self.units_before)
        return round((Decimal(now) - Decimal(then)) / Decimal(then) * 100) if then else None

    @property
    def spark(self) -> str:
        """The daily line, as SVG points in a 100 x 24 box."""
        values = [float(v) for v in self.daily]
        if len(values) < 2:
            return ""
        top = max(values) or 1
        step = 100 / (len(values) - 1)
        return " ".join(f"{i * step:.1f},{22 - v / top * 20:.1f}" for i, v in enumerate(values))


def _amazon(db: Session, marketplace: str, today: date) -> tuple[dict, str | None]:
    start = today - timedelta(days=2 * PULSE_DAYS - 1)
    by_day: dict = defaultdict(lambda: [Decimal(0), 0])
    currency = None
    for day, revenue, units, cur in db.execute(
            select(DailySales.date, func.sum(DailySales.revenue), func.sum(DailySales.units), func.max(DailySales.currency))
            .where(DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.date >= start,
                   DailySales.date <= today).group_by(DailySales.date)):
        by_day[day][0] += Decimal(revenue or 0)
        by_day[day][1] += int(units or 0)
        currency = currency or cur
    return by_day, currency


def _ebay(db: Session, today: date) -> tuple[dict, bool]:
    from app.ebay_models import EbayOrder, EbayOrderLine
    if db.scalar(select(func.count(EbayOrderLine.id))) == 0:
        return {}, False
    start = datetime.combine(today - timedelta(days=2 * PULSE_DAYS - 1), time.min, tzinfo=UTC)
    end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=UTC)
    by_day: dict = defaultdict(lambda: [Decimal(0), 0])
    for when, price, discount, net, quantity in db.execute(
            select(EbayOrder.order_date, EbayOrderLine.price, EbayOrderLine.discount, EbayOrderLine.net, EbayOrderLine.quantity)
            .join(EbayOrder, EbayOrder.id == EbayOrderLine.order_id)
            .where(EbayOrder.order_date >= start, EbayOrder.order_date < end, EbayOrderLine.marketplace == "EBAY_GB")):
        if not net or net <= 0:
            continue
        day = (when if when.tzinfo else when.replace(tzinfo=UTC)).date()
        value = Decimal(price or 0) * net / (quantity or net) - Decimal(discount or 0)
        by_day[day][0] += value
        by_day[day][1] += net
    return by_day, True


def _fill(pulse: Pulse, by_day: dict, today: date) -> Pulse:
    first = today - timedelta(days=PULSE_DAYS - 1)
    for day, (sales, units) in by_day.items():
        if day >= first:
            pulse.sales += sales
            pulse.units += units
        else:
            pulse.before += sales
            pulse.units_before += units
    pulse.daily = [(by_day[first + timedelta(days=i)][0] if pulse.money else by_day[first + timedelta(days=i)][1])
                   if (first + timedelta(days=i)) in by_day else 0 for i in range(PULSE_DAYS)]
    pulse.sales = pulse.sales.quantize(Decimal("1"))
    return pulse


def sales_pulse(db: Session, today: date, france: bool = True) -> list[Pulse]:
    out = []
    uk, uk_currency = _amazon(db, "UK", today)
    out.append(_fill(Pulse("amazon_uk", "Amazon UK", SYMBOLS.get(uk_currency or "GBP", "£")), uk, today))
    fr: dict = {}
    if france:
        fr, fr_currency = _amazon(db, "FR", today)
        out.append(_fill(Pulse("amazon_fr", "Amazon France", SYMBOLS.get(fr_currency or "EUR", "€")), fr, today))
    else:
        out.append(Pulse("amazon_fr", "Amazon France", "€", note="Not synced"))
    ebay, synced = _ebay(db, today)
    out.append(_fill(Pulse("ebay", "eBay UK"), ebay, today) if synced else Pulse("ebay", "eBay UK", note="Not synced yet"))
    every: dict = defaultdict(lambda: [Decimal(0), 0])
    for source in (uk, fr, ebay):
        for day, (_, units) in source.items():
            every[day][1] += units
    out.append(_fill(Pulse("all", "All channels", money=False), every, today))
    return out


# ---------------------------------------------------------------- compliance


@dataclass
class Check:
    key: str
    label: str
    failing: int | None  # None: can't tell (no data yet)
    detail: str
    href: str

    @property
    def ok(self) -> bool:
        return self.failing == 0


def compliance(db: Session, user, today: date, amazon_rows=None, listing_kpis: dict | None = None) -> list[Check]:
    checks = []
    if can(user, "orders.view"):
        open_orders = select(PurchaseOrder).where(PurchaseOrder.is_test.is_(False))
        deposit = [o for o in db.scalars(open_orders.where(PurchaseOrder.status == "in_production"))
                   if (o.deposit_value or 0) > 0 and o.deposit_paid_date is None]
        checks.append(Check("deposit", "Deposit paid date on orders in production", len(deposit),
                            ", ".join(o.po_number for o in deposit[:6]) or "Every order in production has its deposit date.",
                            "/orders?status=in_production"))
        since = datetime.combine(today - timedelta(days=RECENT_ORDER_DAYS), time.min, tzinfo=UTC)
        balance = [o for o in db.scalars(open_orders.where(PurchaseOrder.status.in_(("ready_for_shipment", "completed")),
                                                           PurchaseOrder.balance_terms == "before_shipment"))
                   if o.balance_paid_date is None and (o.status == "ready_for_shipment" or (o.updated_at and _aware(o.updated_at) >= since))]
        checks.append(Check("balance", "Balance paid date before shipping", len(balance),
                            ", ".join(o.po_number for o in balance[:6]) or "Orders ready to ship (and recently completed) have it.",
                            "/orders?status=ready_for_shipment"))
    if can(user, "shipments.view"):
        legs = [leg for leg in db.scalars(select(ShipmentLeg).join(Shipment).where(ShipmentLeg.status.in_(("booked", "in_transit"))))
                if not leg.shipment.cancelled]
        tracked = set(db.scalars(select(ShipmentTracking.leg_id).where(ShipmentTracking.leg_id.in_([leg.id for leg in legs] or [0]))))
        no_tracking = [leg for leg in legs if leg.status == "in_transit" and leg.id not in tracked]
        checks.append(Check("tracking", "Tracking number on shipments in transit", len(no_tracking),
                            ", ".join(sorted({leg.shipment.shipment_number for leg in no_tracking})[:6]) or "Every shipment in transit has tracking.",
                            "/shipments"))
        no_eta = [leg for leg in legs if leg.eta is None]
        checks.append(Check("eta", "ETA on open shipments", len(no_eta),
                            ", ".join(sorted({leg.shipment.shipment_number for leg in no_eta})[:6]) or "Every booked or moving shipment has an ETA.",
                            "/shipments"))
        if amazon_rows is not None:
            missing = [r for r in amazon_rows if any("tracking" in f"{i.label} {i.text}".lower() for i in r.issues)]
            checks.append(Check("fba_tracking", "Tracking entered on Amazon FBA shipments", len(missing),
                                ", ".join(r.shipment.fba_id for r in missing[:6]) or "Amazon has tracking for every shipment on its way.",
                                "/shipments/amazon"))
    if can(user, "product_cost.view"):
        from app.services import missing_costs
        rows = missing_costs.missing(db, today)
        checks.append(Check("costs", "Product cost on every product sold", len(rows),
                            ", ".join(r.product.master_sku for r in rows[:6]) or "Every product sold or listed has a cost.",
                            "/products/cost"))
    if can(user, "products.view"):
        from app.models import ProductVariant
        no_barcode = list(db.scalars(select(ProductVariant.master_sku).where(ProductVariant.status == "active",
                                                                            ProductVariant.barcode.is_(None))))
        checks.append(Check("barcode", "Barcode (GTIN) on active products", len(no_barcode),
                            ", ".join(no_barcode[:6]) or "Every active product has a barcode.", "/catalogue"))
    if can(user, "reports.listing_health.view"):
        k = listing_kpis
        problems = None if k is None else k["not_buyable"] + k["errors"]
        checks.append(Check("listings", "Amazon listings buyable and without errors", problems,
                            "Not checked yet (Listing Health)." if k is None else
                            f"{k['not_buyable']} can't be bought, {k['errors']} with errors." if problems else "Every listing is buyable, no errors.",
                            "/reports/amazon/listing-health"))
    if can(user, "settings.manage"):
        from app.services.manual_sync import AMAZON_JOBS
        since = datetime.now(UTC) - timedelta(days=FAILED_SYNC_DAYS)
        failed = []
        for job, label in AMAZON_JOBS.items():
            run = db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()).limit(1))
            if run is not None and run.status == "failed" and _aware(run.started_at) >= since:
                failed.append(label)
        checks.append(Check("syncs", "Amazon syncs working", len(failed), ", ".join(failed) or "The last run of each sync worked.",
                            "/accounts/amazon"))
        from app.models import CompanyProfile
        from app.services.company import missing_labels
        profile = db.get(CompanyProfile, 1)
        gaps = missing_labels(profile) if profile else ["everything"]
        checks.append(Check("company", "Company details complete", len(gaps), ", ".join(gaps[:6]) or "All filled in.", "/settings"))
    return checks


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
