"""Amazon Profit & Loss (Reports → Amazon reports → Profit & Loss).

One calculation, used by the dashboard, the SKU detail, the trend chart and the exports, so
they always agree. From the money lines Amazon posted (amazon_financial_events, in GBP):

    revenue      = sales (product price) + shipping charges + gift wrap + promotions
    Amazon fees  = referral, FBA, closing, digital services, refund admin, storage, aged
                   inventory, inbound placement, low-inventory, removal, subscription and
                   other fees, net of reimbursements (which are income)
    refunds      = money returned to customers (net of fees Amazon gives back, which sit in fees)
    ads          = Sponsored Products charges (excluding the VAT on them)
    storage      = Amazon's storage and aged-inventory fees, plus the storage costs entered by
                   hand per month (Reports → Storage costs), spread over the month's days
    COGS         = units sold × the product's landed cost valid on the sale day. Returned units
                   are never resold, so a return never reduces COGS: only the refund shows.
    net profit   = revenue + Amazon fees + refunds + ads − COGS   (fees, refunds, ads are negative)

VAT: when the company is VAT-registered and "excluding VAT" is chosen, revenue, promotions and
refunds are divided by 1 + the marketplace's VAT rate. Amazon's fees are shown including VAT
(as posted) unless "Amazon fees excluding VAT" is chosen: then each fee (not reimbursements) is
divided by 1 + the UK VAT rate (Amazon charges UK VAT on its fees to a UK business).
Manual storage costs are counted as entered, and only in the all-marketplaces view.
Taxes Amazon collects or withholds are pass-through: in reconciliation, not in profit.
Costs that aren't tied to a SKU (subscription, ads, storage without SKU detail) are one
"Unallocated" line, or shared across SKUs by revenue. Recent orders Amazon hasn't posted yet
are estimated from the orders report and the Product Fees API, and flagged as estimated.
"""
from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.amazon_finance_models import AmazonFeeEstimate, AmazonFinancialEvent, AmazonFxRate, AmazonSettlement
from app.models import CompanyProfile, DailySales, ProductVariant, Sku, SyncRun
from app.services.amazon_finance import AMAZON_FEES, CATEGORIES, REVENUE
from app.services.product_costs import CostBook

ZERO = Decimal("0")
PERIODS = {
    "7d": "Last 7 days", "30d": "Last 30 days", "this_month": "This month", "last_month": "Last month",
    "3m": "Last 3 months", "6m": "Last 6 months", "ytd": "Year to date", "12m": "Last 12 months", "custom": "Custom",
}
STORAGE = ("storage_fee", "aged_inventory_fee")
OTHER_FEES = tuple(c for c in AMAZON_FEES if c not in ("referral_fee", "fba_fee") + STORAGE)
UNALLOCATED = "unallocated"
COLUMNS = ("units", "revenue", "referral", "fba", "storage", "other", "refunds", "ads", "cogs", "net", "margin", "roi",
           "per_unit")


def months_back(day: date, months: int) -> date:
    month = day.month - months
    year = day.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def period_range(period: str, today: date, start: date | None = None, end: date | None = None) -> tuple[date, date]:
    """The first and last day (inclusive) of a period."""
    if period == "custom" and start and end:
        return (start, end) if start <= end else (end, start)
    first_of_month = today.replace(day=1)
    ranges = {
        "7d": (today - timedelta(days=6), today),
        "30d": (today - timedelta(days=29), today),
        "this_month": (first_of_month, today),
        "last_month": (months_back(first_of_month, 1), first_of_month - timedelta(days=1)),
        "3m": (months_back(today, 3) + timedelta(days=1), today),
        "6m": (months_back(today, 6) + timedelta(days=1), today),
        "ytd": (date(today.year, 1, 1), today),
        "12m": (months_back(today, 12) + timedelta(days=1), today),
    }
    return ranges.get(period, ranges["30d"])


def compare_range(start: date, end: date, compare: str) -> tuple[date, date]:
    if compare == "last_year":
        return months_back(start, 12), months_back(end, 12)
    length = (end - start).days + 1
    return start - timedelta(days=length), start - timedelta(days=1)


@dataclass
class Filters:
    start: date
    end: date
    marketplace: str = "all"  # UK, FR or all
    skus: tuple[str, ...] = ()  # row keys; empty = all
    group: str = "master"  # master or amazon
    compare: str = "previous"  # previous or last_year
    vat: str = "excl"  # excl or incl
    allocate: str = "unallocated"  # unallocated or revenue
    fee_vat: str = "incl"  # Amazon fees including VAT (as posted) or excluding it


@dataclass
class Row:
    key: str
    label: str
    name: str = ""
    image: str | None = None
    variant_id: int | None = None
    mapped: bool = True
    units: int = 0
    refunded_units: int = 0
    revenue: Decimal = ZERO
    referral: Decimal = ZERO
    fba: Decimal = ZERO
    storage: Decimal = ZERO
    other: Decimal = ZERO
    refunds: Decimal = ZERO
    ads: Decimal = ZERO
    cogs: Decimal = ZERO
    missing_cost_units: int = 0
    estimated_units: int = 0
    estimated_revenue: Decimal = ZERO
    categories: dict = field(default_factory=lambda: defaultdict(lambda: ZERO))

    @property
    def fees(self) -> Decimal:
        return self.referral + self.fba + self.storage + self.other

    @property
    def missing_cost(self) -> bool:
        return self.missing_cost_units > 0

    @property
    def net(self) -> Decimal:
        return self.revenue + self.fees + self.refunds + self.ads - self.cogs

    @property
    def margin(self) -> Decimal | None:
        return (self.net / self.revenue * 100) if self.revenue else None

    @property
    def roi(self) -> Decimal | None:
        return (self.net / self.cogs * 100) if self.cogs and not self.missing_cost else None

    @property
    def per_unit(self) -> Decimal | None:
        return (self.net / self.units) if self.units else None

    def add(self, other: "Row", share: Decimal = Decimal("1")) -> None:
        for name in ("revenue", "referral", "fba", "storage", "other", "refunds", "ads", "cogs", "estimated_revenue"):
            setattr(self, name, getattr(self, name) + getattr(other, name) * share)
        if share == 1:
            for name in ("units", "refunded_units", "missing_cost_units", "estimated_units"):
                setattr(self, name, getattr(self, name) + getattr(other, name))
        for category, amount in other.categories.items():
            self.categories[category] += amount * share


@dataclass
class Report:
    filters: Filters
    rows: list[Row]
    total: Row
    trend: list[tuple[str, Decimal, Decimal]]  # (bucket label, revenue, net profit)
    trend_unit: str
    breakdown: list[tuple[str, str, Decimal]]  # (category, label, amount)
    charge_types: dict[str, list[tuple[str, Decimal]]]
    estimated: bool
    missing_costs: list[Row]
    costs_used: dict[str, list] = field(default_factory=dict)
    manual_storage: Decimal = ZERO  # the storage costs entered by hand counted in this period (negative)


def _vat_factors(db: Session, filters: Filters) -> dict[str | None, Decimal]:
    company = db.get(CompanyProfile, 1)
    if filters.vat != "excl" or (company is not None and not company.vat_registered):
        return defaultdict(lambda: Decimal("1"))
    uk = Decimal(company.vat_rate_uk if company else 20)
    fr = Decimal(company.vat_rate_fr if company else 20)
    factors = defaultdict(lambda: 1 + fr / 100)  # other EU marketplaces: the FR rate
    factors["UK"] = 1 + uk / 100
    factors[None] = 1 + uk / 100
    return factors


def _bucket(day: date, unit: str) -> tuple[date, str]:
    if unit == "day":
        return day, day.strftime("%d %b")
    if unit == "week":
        monday = day - timedelta(days=day.weekday())
        return monday, monday.strftime("w/c %d %b")
    first = day.replace(day=1)
    return first, first.strftime("%b %Y")


def _fee_vat_factor(db: Session, filters: Filters) -> Decimal:
    if filters.fee_vat != "excl":
        return Decimal("1")
    company = db.get(CompanyProfile, 1)
    return 1 + Decimal(company.vat_rate_uk if company and company.vat_rate_uk is not None else 20) / 100


FEES_WITH_VAT = tuple(c for c in AMAZON_FEES if c != "reimbursement")


def manual_storage_by_day(db: Session, start: date, end: date) -> dict[date, Decimal]:
    """Storage costs entered by hand (one amount per month), spread evenly over each month's
    days; the days from `start` to `end`, as positive amounts."""
    from app.models import StorageCost

    first = start.replace(day=1)
    found: dict[date, Decimal] = {}
    for entry in db.scalars(select(StorageCost).where(StorageCost.month >= first, StorageCost.month <= end)):
        days = calendar.monthrange(entry.month.year, entry.month.month)[1]
        daily = Decimal(entry.amount_gbp) / days
        for n in range(days):
            day = entry.month + timedelta(days=n)
            if start <= day <= end:
                found[day] = found.get(day, ZERO) + daily
    return found


def trend_unit(start: date, end: date) -> str:
    days = (end - start).days + 1
    return "day" if days <= 45 else "week" if days <= 200 else "month"


def _gbp_rate(db: Session, currency: str) -> Decimal:
    if currency == "GBP":
        return Decimal("1")
    rate = db.scalar(select(AmazonFxRate.rate_to_gbp).where(AmazonFxRate.currency == currency)
                     .order_by(AmazonFxRate.date.desc()).limit(1))
    return rate or Decimal("1")


def build(db: Session, filters: Filters, detail: bool = True) -> Report:
    """The whole report for these filters. `detail=False` skips the trend and breakdown (for
    the comparison period)."""
    vat = _vat_factors(db, filters)
    fee_vat = _fee_vat_factor(db, filters)
    costs = CostBook.load(db)
    skus = {s.id: s for s in db.scalars(select(Sku))}
    variants = {v.id: v for v in db.scalars(select(ProductVariant))}
    rows: dict[str, Row] = {}
    unit = trend_unit(filters.start, filters.end)
    trend: dict[date, list] = {}
    costs_used: dict[str, set] = defaultdict(set)
    charge_types: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))

    def row_for(sku_id: int | None, seller_sku: str | None) -> Row:
        sku = skus.get(sku_id) if sku_id else None
        if sku is None and not seller_sku:
            key = UNALLOCATED
            if key not in rows:
                rows[key] = Row(key, "Unallocated", "Account-level costs not tied to a SKU", mapped=True)
            return rows[key]
        variant = variants.get(sku.master_variant_id) if sku and sku.master_variant_id else None
        if filters.group == "master" and variant is not None:
            key = f"m{variant.id}"
            if key not in rows:
                rows[key] = Row(key, variant.master_sku, variant.name, variant.image_urls[0] if variant.image_urls else None,
                                variant.id)
            return rows[key]
        key = f"s{sku.id}" if sku else f"x{seller_sku}"
        if key not in rows:
            rows[key] = Row(key, sku.seller_sku if sku else seller_sku, (sku.title or "") if sku else "",
                            sku.image_url if sku else None, variant.id if variant else None,
                            mapped=variant is not None)
        return rows[key]

    def bucket(day: date) -> list:
        start, label = _bucket(day, unit)
        return trend.setdefault(start, [label, ZERO, ZERO])

    query = select(AmazonFinancialEvent).where(AmazonFinancialEvent.posted_date >= filters.start,
                                               AmazonFinancialEvent.posted_date <= filters.end)
    if filters.marketplace in ("UK", "FR"):
        query = query.where(AmazonFinancialEvent.marketplace == filters.marketplace)
    last_sale: dict[str, date] = {}
    for event in db.scalars(query):
        category = event.category
        amount = event.amount_gbp
        if category in REVENUE or category == "refund":
            amount = (amount / vat[event.marketplace]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif category in FEES_WITH_VAT and fee_vat != 1:
            amount = (amount / fee_vat).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if detail:
            charge_types[category][event.charge_type] += amount
        if category == "tax":
            continue
        row = row_for(event.sku_id, event.seller_sku)
        row.categories[category] += amount
        b = bucket(event.posted_date) if detail else None
        if category in REVENUE:
            row.revenue += amount
            if category == "sales" and event.quantity:
                row.units += event.quantity
                last_sale[event.marketplace or "UK"] = max(last_sale.get(event.marketplace or "UK", event.posted_date),
                                                            event.posted_date)
                variant_id = skus[event.sku_id].master_variant_id if event.sku_id in skus else None
                entry = costs.entry(variant_id, event.posted_date)
                if entry is None:
                    row.missing_cost_units += event.quantity
                else:
                    row.cogs += entry.unit_cost_gbp * event.quantity
                    costs_used[row.key].add(entry)
                    if b:
                        b[2] -= entry.unit_cost_gbp * event.quantity
        elif category == "refund":
            row.refunds += amount
            if event.quantity and event.charge_type == "Principal":
                row.refunded_units += event.quantity
        elif category == "referral_fee":
            row.referral += amount
        elif category == "fba_fee":
            row.fba += amount
        elif category in STORAGE:
            row.storage += amount
        elif category == "advertising":
            row.ads += amount
        else:
            row.other += amount
        if b:
            if category in REVENUE:
                b[1] += amount
            b[2] += amount

    # Storage costs entered by hand: account-level, all marketplaces only (they aren't per marketplace).
    manual = ZERO
    if filters.marketplace == "all":
        by_day = manual_storage_by_day(db, filters.start, filters.end)
        manual = -sum(by_day.values(), ZERO).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if manual:
            row = row_for(None, None)
            row.storage += manual
            row.categories["manual_storage"] += manual
            if detail:
                for day, amount in by_day.items():
                    bucket(day)[2] -= amount

    estimated = _add_estimates(db, filters, row_for, last_sale, vat, costs, skus, costs_used, bucket if detail else None,
                               fee_vat)

    # Account-level costs: one line, or shared across SKUs by revenue.
    if filters.allocate == "revenue" and UNALLOCATED in rows:
        pool = rows.pop(UNALLOCATED)
        earners = [r for r in rows.values() if r.revenue > 0]
        total_revenue = sum((r.revenue for r in earners), ZERO)
        if total_revenue:
            for r in earners:
                r.add(replace(pool, units=0, refunded_units=0, missing_cost_units=0, estimated_units=0,
                              revenue=ZERO, estimated_revenue=ZERO,
                              categories={k: v for k, v in pool.categories.items() if k not in REVENUE}),
                      r.revenue / total_revenue)
        else:
            rows[UNALLOCATED] = pool
    selected = [r for r in rows.values() if not filters.skus or r.key in filters.skus]
    total = Row("total", "Total")
    for r in selected:
        total.add(r)
    for r in selected:
        for name in ("revenue", "referral", "fba", "storage", "other", "refunds", "ads", "cogs"):
            setattr(r, name, getattr(r, name).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    for name in ("revenue", "referral", "fba", "storage", "other", "refunds", "ads", "cogs"):
        setattr(total, name, sum((getattr(r, name) for r in selected), ZERO))
    breakdown = [(c, label, total.categories.get(c, ZERO)) for c, label in CATEGORIES.items()
                 if c != "tax" and total.categories.get(c)] if detail else []
    if detail and total.categories.get("manual_storage"):
        breakdown.append(("manual_storage", "Storage costs entered by hand", total.categories["manual_storage"]))
    tax = sum(charge_types["tax"].values(), ZERO) if detail else ZERO
    if tax:
        breakdown.append(("tax", CATEGORIES["tax"], tax))
    trend_rows = [(label, revenue, net) for _, (label, revenue, net) in sorted(trend.items())] if detail else []
    return Report(filters, sorted(selected, key=lambda r: (r.key == UNALLOCATED, -r.revenue)), total, trend_rows, unit,
                  breakdown, {c: sorted(v.items()) for c, v in charge_types.items()}, estimated,
                  [r for r in selected if r.missing_cost],
                  {k: sorted(v, key=lambda c: c.effective_from) for k, v in costs_used.items()}, manual)


def _add_estimates(db, filters, row_for, last_sale, vat, costs, skus, costs_used, bucket, fee_vat=Decimal("1")) -> bool:
    """Orders from the orders report after the last day Amazon posted sales for: revenue
    from the order, fees from the Product Fees API estimate. Flagged as estimated."""
    query = select(DailySales).where(DailySales.channel == "amazon", DailySales.date >= filters.start,
                                     DailySales.date <= filters.end, DailySales.units > 0)
    if filters.marketplace in ("UK", "FR"):
        query = query.where(DailySales.marketplace == filters.marketplace)
    # The last day Amazon has posted sales for, in each marketplace (whatever the period).
    latest = db.execute(select(AmazonFinancialEvent.marketplace, func.max(AmazonFinancialEvent.posted_date))
                        .where(AmazonFinancialEvent.category == "sales")
                        .group_by(AmazonFinancialEvent.marketplace)).all()
    posted_until = {m or "UK": d for m, d in latest}
    if not posted_until:
        return False  # no posted sales at all: nothing to estimate against
    estimates = {(e.seller_sku, e.marketplace): e for e in db.scalars(select(AmazonFeeEstimate))}
    found = False
    for sale in db.scalars(query):
        cutoff = posted_until.get(sale.marketplace)
        if cutoff is None or sale.date <= cutoff:
            continue
        sku = skus.get(sale.sku_id)
        if sku is None:
            continue
        found = True
        rate = _gbp_rate(db, sale.currency)
        row = row_for(sku.id, sku.seller_sku)
        revenue = (Decimal(sale.revenue) * rate / vat[sale.marketplace]).quantize(Decimal("0.01"))
        row.revenue += revenue
        row.estimated_revenue += revenue
        row.categories["sales"] += revenue
        row.units += sale.units
        row.estimated_units += sale.units
        estimate = estimates.get((sku.seller_sku, sale.marketplace))
        if estimate is not None and estimate.error is None:
            rate = rate / fee_vat  # treated like posted fees (including VAT unless excluded)
            row.referral -= estimate.referral_fee * rate * sale.units
            row.fba -= estimate.fba_fee * rate * sale.units
            row.other -= estimate.other_fees * rate * sale.units
            row.categories["referral_fee"] -= estimate.referral_fee * rate * sale.units
            row.categories["fba_fee"] -= estimate.fba_fee * rate * sale.units
            row.categories["other_fee"] -= estimate.other_fees * rate * sale.units
        entry = costs.entry(sku.master_variant_id, sale.date)
        if entry is None:
            row.missing_cost_units += sale.units
        else:
            row.cogs += entry.unit_cost_gbp * sale.units
            costs_used[row.key].add(entry)
        if bucket:
            b = bucket(sale.date)
            b[1] += revenue
            b[2] += revenue - (entry.unit_cost_gbp * sale.units if entry else ZERO)
    return found


def change(now: Decimal | int | None, before: Decimal | int | None) -> Decimal | None:
    """% change from the comparison period (None when there's nothing to compare with)."""
    if now is None or before in (None, 0):
        return None
    return (Decimal(now) - Decimal(before)) / abs(Decimal(before)) * 100


def kpis(report: Report, comparison: Report | None) -> list[dict]:
    t, c = report.total, comparison.total if comparison else None
    items = [("Revenue", t.revenue, c.revenue if c else None, "money"),
             ("Units sold", t.units, c.units if c else None, "count"),
             ("Amazon fees", t.fees, c.fees if c else None, "money"),
             ("Ad spend", t.ads, c.ads if c else None, "money"),
             ("Refunds", t.refunds, c.refunds if c else None, "money"),
             ("COGS", t.cogs, c.cogs if c else None, "money"),
             ("Net profit", t.net, c.net if c else None, "money"),
             ("Margin %", t.margin, c.margin if c else None, "percent"),
             ("ROI %", t.roi, c.roi if c else None, "percent"),
             ("Profit per unit", t.per_unit, c.per_unit if c else None, "money")]
    return [{"label": label, "value": value, "previous": previous, "kind": kind,
             "change": (value - previous) if kind == "percent" and value is not None and previous is not None
             else change(value, previous) if kind != "percent" else None}
            for label, value, previous, kind in items]


def waterfall(total: Row) -> list[tuple[str, Decimal]]:
    return [("Revenue", total.revenue), ("Amazon fees", total.fees), ("Refunds", total.refunds), ("Ads", total.ads),
            ("COGS", -total.cogs), ("Net profit", total.net)]


def last_synced(db: Session) -> datetime | None:
    return db.scalar(select(func.max(SyncRun.finished_at)).where(
        SyncRun.job.in_(("sync_finances", "backfill_finances")), SyncRun.status == "success"))


# ---------------------------------------------------------------- settlement reconciliation


@dataclass
class Reconciliation:
    settlement: AmazonSettlement
    events_total: Decimal  # every posted money line in the settlement window, incl. taxes
    reserves: Decimal  # money Amazon held back or released (in the payout, not the P&L)
    expected: Decimal
    difference: Decimal

    @property
    def matched(self) -> bool:
        return abs(self.difference) <= Decimal("0.05")


def reconcile(db: Session, start: date, end: date, marketplace: str = "all") -> list[Reconciliation]:
    """Each settlement overlapping the period: Amazon's payout against our money lines for
    the same window and currency (plus reserve movements)."""
    query = select(AmazonSettlement).where(AmazonSettlement.end_at >= datetime.combine(start, datetime.min.time(), UTC),
                                           AmazonSettlement.start_at <= datetime.combine(end, datetime.max.time(), UTC))
    if marketplace in ("UK", "FR"):
        query = query.where(AmazonSettlement.marketplace == marketplace)
    results = []
    for settlement in db.scalars(query.order_by(AmazonSettlement.start_at.desc())):
        events = db.scalar(select(func.coalesce(func.sum(AmazonFinancialEvent.amount), 0)).where(
            AmazonFinancialEvent.currency == settlement.currency,
            AmazonFinancialEvent.posted_at >= settlement.start_at,
            AmazonFinancialEvent.posted_at < settlement.end_at)) or ZERO
        reserves = sum((line.amount for line in settlement.lines if line.is_reserve), ZERO)
        expected = Decimal(events) + reserves
        results.append(Reconciliation(settlement, Decimal(events), reserves, expected,
                                      Decimal(settlement.total_amount) - expected))
    return results
