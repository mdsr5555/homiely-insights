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
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.amazon_finance_models import AmazonFeeEstimate, AmazonFinancialEvent, AmazonFxRate, AmazonSettlement, AmazonSettlementLine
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
ACCOUNT_LEVEL = "Account-level costs"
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


def compare_range(start: date, end: date) -> tuple[date, date]:
    """The comparison period: the same number of days, immediately before."""
    length = (end - start).days + 1
    return start - timedelta(days=length), start - timedelta(days=1)


ACCOUNTS = {"UK": "Amazon UK", "FR": "Amazon France"}
ACCOUNT_CURRENCY = {"UK": "GBP", "FR": "EUR"}
SYMBOLS = {"GBP": "£", "EUR": "€"}


@dataclass
class Filters:
    start: date
    end: date
    marketplace: str = "UK"  # the account: UK or FR, each in its own currency (GBP / EUR)
    skus: tuple[str, ...] = ()  # row keys; empty = all
    compare: bool = True  # with the previous period of the same length
    vat: str = "incl"  # incl (as Amazon posts it) or excl: revenue, refunds and fees alike
    group: str = "master"  # rows by master SKU (an Amazon SKU without one is its own row)

    @property
    def currency(self) -> str:
        return ACCOUNT_CURRENCY.get(self.marketplace, "GBP")

    @property
    def symbol(self) -> str:
        return SYMBOLS[self.currency]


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


def gbp_converter(db: Session, currency: str, end: date):
    """day -> the factor turning GBP into the account's currency on that day (ECB rates, the
    latest on or before the day; 1 for GBP)."""
    if currency == "GBP":
        return lambda day: Decimal("1")
    rates = sorted((d, Decimal(r)) for d, r in db.execute(select(AmazonFxRate.date, AmazonFxRate.rate_to_gbp)
                   .where(AmazonFxRate.currency == currency, AmazonFxRate.date <= end)))
    days = [d for d, _ in rates]

    def factor(day: date) -> Decimal:
        if not rates:
            return Decimal("1") / _gbp_rate(db, currency)
        i = bisect_right(days, day) - 1
        rate = rates[max(i, 0)][1]
        return Decimal("1") / rate if rate else Decimal("1")
    return factor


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
    from_gbp = gbp_converter(db, filters.currency, filters.end)

    def in_account(event) -> Decimal:
        """The event's money in the account's currency (as posted when it's the same)."""
        if event.currency == filters.currency:
            return Decimal(event.amount)
        return (Decimal(event.amount_gbp) * from_gbp(event.posted_date)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    from app.services.landed_cost import with_landed
    # Manual costs, else landed (when switched on); with VAT included, the VAT paid to the supplier too.
    costs = with_landed(db, CostBook.load(db), filters.marketplace, include_vat=filters.vat != "excl")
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
                rows[key] = Row(key, ACCOUNT_LEVEL, "Subscription, storage and other costs not tied to a SKU", mapped=True)
            return rows[key]
        variant = variants.get(sku.master_variant_id) if sku and sku.master_variant_id else None
        if filters.group == "master" and variant is not None:
            key = f"m{variant.id}"
            if key not in rows:
                rows[key] = Row(key, variant.master_sku, variant.name, variant.display_image,
                                variant.id)
            return rows[key]
        key = f"s{sku.id}" if sku else f"x{seller_sku}"
        if key not in rows:
            rows[key] = Row(key, sku.seller_sku if sku else seller_sku, (sku.title or "") if sku else "",
                            sku.display_image if sku else None, variant.id if variant else None,
                            mapped=variant is not None)
        return rows[key]

    def bucket(day: date) -> list:
        start, label = _bucket(day, unit)
        return trend.setdefault(start, [label, ZERO, ZERO])

    # One account at a time: its own marketplace's money only (never another's).
    query = select(AmazonFinancialEvent).where(AmazonFinancialEvent.posted_date >= filters.start,
                                               AmazonFinancialEvent.posted_date <= filters.end,
                                               AmazonFinancialEvent.marketplace == filters.marketplace)
    last_sale: dict[str, date] = {}
    for event in db.scalars(query):
        category = event.category
        amount = in_account(event)
        # Excluding VAT: revenue, refunds and Amazon's fees alike, at the marketplace's rate.
        if category in REVENUE or category == "refund" or category in FEES_WITH_VAT:
            amount = (amount / vat[event.marketplace]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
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
                    cost = entry.unit_cost_gbp * event.quantity * from_gbp(event.posted_date)
                    row.cogs += cost
                    costs_used[row.key].add(entry)
                    if b:
                        b[2] -= cost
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

    # Storage costs entered by hand (GBP): account-level costs of the UK account.
    manual = ZERO
    if filters.marketplace == "UK":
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
                               from_gbp)
    # Account-level costs stay one line (never shared out across SKUs).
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


def _add_estimates(db, filters, row_for, last_sale, vat, costs, skus, costs_used, bucket, from_gbp) -> bool:
    """Orders from the orders report after the last day Amazon posted sales for: revenue
    from the order, fees from the Product Fees API estimate. Flagged as estimated."""
    query = select(DailySales).where(DailySales.channel == "amazon", DailySales.date >= filters.start,
                                     DailySales.date <= filters.end, DailySales.units > 0)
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
        # In the account's currency: as sold, or through GBP.
        rate = Decimal("1") if sale.currency == filters.currency else _gbp_rate(db, sale.currency) * from_gbp(sale.date)
        row = row_for(sku.id, sku.seller_sku)
        revenue = (Decimal(sale.revenue) * rate / vat[sale.marketplace]).quantize(Decimal("0.01"))
        row.revenue += revenue
        row.estimated_revenue += revenue
        row.categories["sales"] += revenue
        row.units += sale.units
        row.estimated_units += sale.units
        estimate = estimates.get((sku.seller_sku, sale.marketplace))
        if estimate is not None and estimate.error is None:
            if estimate.currency != sale.currency:
                rate = Decimal("1") if estimate.currency == filters.currency else _gbp_rate(db, estimate.currency) * from_gbp(sale.date)
            rate = rate / vat[sale.marketplace]  # treated like posted fees (including VAT unless excluded)
            row.referral -= estimate.referral_fee * rate * sale.units
            row.fba -= estimate.fba_fee * rate * sale.units
            row.other -= estimate.other_fees * rate * sale.units
            row.categories["referral_fee"] -= estimate.referral_fee * rate * sale.units
            row.categories["fba_fee"] -= estimate.fba_fee * rate * sale.units
            row.categories["other_fee"] -= estimate.other_fees * rate * sale.units
        entry = costs.entry(sku.master_variant_id, sale.date)
        cost = entry.unit_cost_gbp * sale.units * from_gbp(sale.date) if entry else ZERO
        if entry is None:
            row.missing_cost_units += sale.units
        else:
            row.cogs += cost
            costs_used[row.key].add(entry)
        if bucket:
            b = bucket(sale.date)
            b[1] += revenue
            b[2] += revenue - cost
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


def account_level(report: "Report") -> tuple[Decimal, Decimal]:
    """The account-level costs in the totals (subscription, storage and other costs not tied to
    a SKU), one line never shared out: (its fees, its ads)."""
    row = next((r for r in report.rows if r.key == UNALLOCATED), None)
    return (row.fees, row.ads) if row else (ZERO, ZERO)


def waterfall(total: Row, account: tuple[Decimal, Decimal] = (ZERO, ZERO)) -> list[tuple[str, Decimal]]:
    """Revenue to net profit, with the account-level costs as their own step (it adds up)."""
    fees, ads = account
    return [("Revenue", total.revenue), ("Amazon fees", total.fees - fees), ("Account-level costs", fees + ads),
            ("Refunds", total.refunds), ("Ads", total.ads - ads), ("COGS", -total.cogs), ("Net profit", total.net)]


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


# ---------------------------------------------------------------- settlement check, by kind

KINDS = ("sales", "refunds", "fees", "ads", "tax", "reserve")
KIND_LABELS = {"sales": "Sales", "refunds": "Refunds", "fees": "Amazon fees", "ads": "Advertising", "tax": "VAT and taxes",
               "reserve": "Reserve held / released"}


def settlement_kind(line: AmazonSettlementLine) -> str:
    """A settlement report line as one of KINDS."""
    if line.is_reserve:
        return "reserve"
    what = " ".join(x for x in (line.transaction_type, line.amount_type, line.amount_description) if x).lower()
    refund = "refund" in (line.transaction_type or "").lower()
    if "advertis" in what:
        return "ads"
    if "tax" in (line.amount_description or "").lower() or "withheldtax" in (line.amount_type or "").lower().replace(" ", ""):
        return "tax"
    if (line.amount_type or "") in ("ItemPrice", "Promotion"):
        return "refunds" if refund else "sales"
    return "fees"


def event_kind(category: str) -> str:
    if category in REVENUE:
        return "sales"
    if category == "refund":
        return "refunds"
    if category == "advertising":
        return "ads"
    if category == "tax":
        return "tax"
    return "fees"


@dataclass
class SettlementCheck:
    settlement: AmazonSettlement
    amazon: dict  # kind -> the settlement report's total
    ours: dict  # kind -> our money lines for the same window and currency
    lines_total: Decimal  # the settlement report's lines added up
    only_in_settlement: dict  # kind -> amount on orders we posted outside the window (timing)
    only_in_ours: dict  # kind -> amount on orders in the window that Amazon settled in another period
    orders_outside: int
    orders_elsewhere: int

    @property
    def payout(self) -> Decimal:
        return Decimal(self.settlement.total_amount)

    @property
    def our_payout(self) -> Decimal:
        return sum(self.ours.values(), ZERO) + self.amazon.get("reserve", ZERO)


def settlement_check(db: Session, settlement: AmazonSettlement) -> SettlementCheck:
    """Amazon's settlement report against our money lines (Finances API) for the same window and
    currency, by kind (sales, refunds, fees, ads, tax, reserve), with the timing differences:
    orders this settlement pays that we posted outside its window, and orders we posted inside it
    that Amazon settles in another period."""
    amazon: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_order_amazon: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for line in settlement.lines:
        kind = settlement_kind(line)
        amazon[kind] += Decimal(line.amount)
        if line.order_id and kind != "reserve":
            by_order_amazon[line.order_id][kind] += Decimal(line.amount)
    ours: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_order_ours: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for event in db.scalars(select(AmazonFinancialEvent).where(AmazonFinancialEvent.currency == settlement.currency,
                                                               AmazonFinancialEvent.posted_at >= settlement.start_at,
                                                               AmazonFinancialEvent.posted_at < settlement.end_at)):
        kind = event_kind(event.category)
        ours[kind] += Decimal(event.amount)
        if event.order_id:
            by_order_ours[event.order_id][kind] += Decimal(event.amount)
    only_settlement: dict[str, Decimal] = defaultdict(lambda: ZERO)
    only_ours: dict[str, Decimal] = defaultdict(lambda: ZERO)
    outside = elsewhere = 0
    for order, kinds in by_order_amazon.items():
        if order not in by_order_ours:
            outside += 1
            for kind, amount in kinds.items():
                only_settlement[kind] += amount
    for order, kinds in by_order_ours.items():
        if order not in by_order_amazon:
            elsewhere += 1
            for kind, amount in kinds.items():
                only_ours[kind] += amount
    return SettlementCheck(settlement, dict(amazon), dict(ours), sum((Decimal(l.amount) for l in settlement.lines), ZERO),
                           dict(only_settlement), dict(only_ours), outside, elsewhere)


def last_settlements(db: Session, marketplace: str = "UK", count: int = 2, now: datetime | None = None) -> list[AmazonSettlement]:
    """The last `count` complete settlement periods (ended, paid out or due) for a marketplace."""
    now = now or datetime.now(UTC)
    return list(db.scalars(select(AmazonSettlement).where(AmazonSettlement.marketplace == marketplace,
                                                          AmazonSettlement.end_at <= now)
                           .order_by(AmazonSettlement.end_at.desc()).limit(count)))
