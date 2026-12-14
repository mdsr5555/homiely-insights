"""Amazon Profit & Loss (Reports → Amazon reports → Profit & Loss).

One calculation, used by the dashboard, the SKU detail, the trend chart and the exports, so
they always agree. From the money lines Amazon posted (amazon_financial_events, in GBP):

    revenue      = sales (product price) + shipping charges + gift wrap + promotions
    Amazon fees  = referral, FBA, closing, digital services, refund admin, storage, aged
                   inventory, inbound placement, low-inventory, removal, subscription and
                   other fees, net of reimbursements (which are income)
    refunds      = money returned to customers (net of fees Amazon gives back, which sit in fees)
    ads          = advertising: Sponsored Products, Brands and Display (excluding the VAT on them)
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
from app.models import CompanyProfile, DailySales, ProductGroup, ProductVariant, Sku, SyncRun
from app.services.amazon_finance import AMAZON_FEES, CATEGORIES, REVENUE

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
    group: str = ""  # the master product's product group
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
    ads_estimated: bool = False  # its ads are a share of the account's Sponsored Products charges
    estimated_units: int = 0
    estimated_revenue: Decimal = ZERO
    # Every order placed in the period (ads and organic), by the day it was placed, as Seller
    # Central's Sales dashboard counts them (the all-orders report): TACoS is measured against these, the
    # same way Amazon dates the ad sales. Revenue above is what Amazon has posted (paid out) so far.
    ordered_sales: Decimal = ZERO
    ordered_orders: int = 0
    ordered_known: bool = False  # the orders report has the period (else TACoS falls back to revenue)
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
    def invested(self) -> Decimal:
        """What was spent to make the profit: COGS + ad spend."""
        return self.cogs - self.ads

    @property
    def roi(self) -> Decimal | None:
        """Net profit ÷ (COGS + ad spend), in %; None ("–") only when there's no cost at all."""
        return (self.net / self.invested * 100) if self.invested else None

    @property
    def tacos(self) -> Decimal | None:
        """Total advertising cost of sale: ad spend ÷ every order placed in the period (organic ones
        too), in %. Without the orders report for the period: ÷ the revenue posted."""
        base = self.ordered_sales if self.ordered_known else self.revenue
        return (-self.ads / base * 100) if base > 0 else None

    @property
    def unit_cost(self) -> Decimal | None:
        """The average product cost per unit sold (of the units that have one)."""
        costed = self.units - self.missing_cost_units
        return (self.cogs / costed) if costed > 0 and self.cogs else None

    @property
    def per_unit(self) -> Decimal | None:
        return (self.net / self.units) if self.units else None

    def add(self, other: "Row", share: Decimal = Decimal("1")) -> None:
        for name in ("revenue", "referral", "fba", "storage", "other", "refunds", "ads", "cogs", "estimated_revenue",
                     "ordered_sales"):
            setattr(self, name, getattr(self, name) + getattr(other, name) * share)
        if share == 1:
            for name in ("units", "refunded_units", "missing_cost_units", "estimated_units", "ordered_orders"):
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
    ads_estimated: bool = False  # the account's Sponsored Products charges shared out by revenue
    vat_notes: dict[str, str] = field(default_factory=dict)  # kind -> how VAT is treated (the Breakdown)
    vat_rules: "VatRules | None" = None
    ads_from_api: bool = False  # ad spend per SKU from Amazon Ads (not estimated)


@dataclass(frozen=True)
class VatRules:
    """How VAT sits in one marketplace's money (docs/GUIDE.md, "VAT in Amazon Profit & Loss").

    Including VAT shows the money as it flows (what buyers paid, the fees and ads as charged);
    excluding VAT takes the VAT out where there is some: `revenue` (sales, promotions, refunds)
    at the marketplace's rate, `fees` (Amazon's fees, storage included) at the fee rate. Ads are
    posted excluding VAT, with any VAT on them as a separate line: added back including VAT.
    Reimbursements carry no VAT."""
    marketplace: str
    revenue: bool
    rate: Decimal
    fees: bool
    fee_rate: Decimal
    notes: tuple[tuple[str, str], ...]

    @property
    def revenue_factor(self) -> Decimal:
        return 1 + self.rate / 100 if self.revenue else Decimal("1")

    @property
    def fee_factor(self) -> Decimal:
        return 1 + self.fee_rate / 100 if self.fees else Decimal("1")


ORDER_VAT = ("Tax", "ShippingTax", "GiftWrapTax")


def is_order_vat(event_type: str | None, charge_type: str | None) -> bool:
    """The VAT on an order or a refund, posted as its own line: the Tax line (Amazon's VAT
    Calculation Service) and, where Amazon is the deemed supplier, the same VAT withheld."""
    return event_type in ("ShipmentEvent", "RefundEvent") and bool(charge_type) and (
        charge_type in ORDER_VAT or charge_type.startswith("MarketplaceFacilitator"))


def vat_rules(company: CompanyProfile | None, marketplace: str) -> VatRules:
    registered = company.vat_registered if company is not None else True
    uk = Decimal(company.vat_rate_uk if company is not None else 20)
    fr = Decimal(company.vat_rate_fr if company is not None else 20)
    if marketplace == "FR":
        return VatRules("FR", True, fr, registered, uk, (
            ("revenue", f"Amazon posts each sale without VAT, with the French VAT ({fr:g}%) as its own Tax line, and takes the same "
                        "VAT back as \"VAT withheld\": it's the deemed supplier (EU marketplace facilitator rules for a seller not "
                        "established in the EU, with stock in France) and pays it to the French tax office. So we keep the price "
                        "without VAT in both modes; including VAT shows the Tax line and the VAT withheld, which cancel out."),
            ("refunds", "Refunds the same: posted without VAT, the VAT refunded and the VAT Amazon gives back cancel out."),
            ("fees", (f"Since August 2024 Amazon invoices a UK-established seller's fees for every marketplace from its UK branch, "
                      f"with UK VAT ({uk:g}%), reclaimed in our VAT return. The fees are posted including it (the payout only "
                      f"adds up that way). Excluding VAT: ÷ {1 + uk / 100:g}.") if registered else
             "Not VAT-registered: the VAT on fees is a cost, kept in."),
            ("ads", "Amazon ads for Amazon France are invoiced under the reverse charge (no VAT on them): the same "
                    "in both modes; any VAT Amazon does post on them is added back including VAT."),
            ("reimbursement", "Reimbursements (lost or damaged stock): compensation, no VAT."),
            ("tax", "Other taxes Amazon posts: passed to the tax offices, never in profit."),
        ))
    revenue = registered
    return VatRules("UK", revenue, uk, registered, uk, (
        ("revenue", f"Amazon posts each sale without VAT, with the UK VAT ({uk:g}%) as its own Tax line (Amazon's VAT Calculation "
                    "Service). We pay that VAT to HMRC in our VAT return. Including VAT adds the Tax line back (what buyers paid); "
                    "excluding VAT leaves it out."),
        ("refunds", "Refunds the same: posted without VAT, with the VAT refunded as its own line (added back including VAT)."),
        ("fees", (f"Amazon charges UK VAT ({uk:g}%) on its fees (referral, FBA, storage and the rest), reclaimed in our VAT return. "
                  f"The fees are posted including it (the payout only adds up that way). Excluding VAT: ÷ {1 + uk / 100:g}.")
         if registered else "Not VAT-registered: the VAT on fees is a cost, kept in."),
        ("ads", "Amazon ads are posted excluding VAT, with the UK VAT on them as its own line: including VAT adds it back."),
        ("reimbursement", "Reimbursements (lost or damaged stock): compensation, no VAT."),
        ("tax", "Other taxes Amazon posts: passed to HMRC or reclaimed, never in profit."),
    ))


def _vat_factors(db: Session, filters: Filters) -> dict[str | None, Decimal]:
    """The revenue divisor per marketplace for `filters.vat` (estimates use it)."""
    if filters.vat != "excl":
        return defaultdict(lambda: Decimal("1"))
    company = db.get(CompanyProfile, 1)
    factors = defaultdict(lambda: vat_rules(company, "FR").revenue_factor)
    factors["UK"] = factors[None] = vat_rules(company, "UK").revenue_factor
    factors["FR"] = vat_rules(company, "FR").revenue_factor
    return factors


def ordered(db: Session, filters: Filters, mode: str = "excl") -> dict[int, tuple[Decimal, int]]:
    """Every order placed in the period, per SKU id: (sales, order items), in the account's
    currency, excluding VAT unless `mode` is "incl". From the all-orders report (by order date), the
    figures of Seller Central's Sales dashboard ("Ordered product sales", "Total order items"),
    dated by the day the order was placed like Amazon's ad sales."""
    vat = _vat_factors(db, replace(filters, vat=mode))
    from_gbp = gbp_converter(db, filters.currency, filters.end)
    out: dict[int, tuple[Decimal, int]] = {}
    for sale in db.scalars(select(DailySales).where(DailySales.channel == "amazon", DailySales.marketplace == filters.marketplace,
                                                    DailySales.date >= filters.start, DailySales.date <= filters.end)):
        rate = Decimal("1") if sale.currency == filters.currency else _gbp_rate(db, sale.currency) * from_gbp(sale.date)
        sales, orders = out.get(sale.sku_id, (ZERO, 0))
        out[sale.sku_id] = (sales + Decimal(sale.revenue or 0) * rate / vat[sale.marketplace], orders + (sale.orders or 0))
    return out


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
    memo: dict[date, Decimal] = {}

    def factor(day: date) -> Decimal:
        if day in memo:
            return memo[day]
        if not rates:
            found = Decimal("1") / _gbp_rate(db, currency)
        else:
            i = bisect_right(days, day) - 1
            rate = rates[max(i, 0)][1]
            found = Decimal("1") / rate if rate else Decimal("1")
        memo[day] = found
        return found
    return factor


FEES_WITH_VAT = tuple(c for c in AMAZON_FEES if c != "reimbursement")
MONEY = ("revenue", "referral", "fba", "storage", "other", "refunds", "ads", "cogs", "estimated_revenue")
CENTS = Decimal("0.01")


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENTS, rounding=ROUND_HALF_UP)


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


class _Mode:
    """One VAT mode's report while it's built (both are built in one pass over the money)."""

    def __init__(self, mode: str, detail: bool):
        self.mode, self.detail = mode, detail
        self.rows: dict[str, Row] = {}
        self.trend: dict[date, list] = {}
        self.costs_used: dict[str, set] = defaultdict(set)
        self.charge_types: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
        self.ads_from_api = False  # Amazon Ads reports gave each SKU's own spend


def build(db: Session, filters: Filters, detail: bool = True) -> Report:
    """The whole report for these filters (`filters.vat`). `detail=False` skips the trend and
    breakdown (for the comparison period)."""
    return build_both(db, filters, detail)[filters.vat]


def build_both(db: Session, filters: Filters, detail: bool = True) -> dict[str, Report]:
    """The report including and excluding VAT, from one pass over the money: {"incl", "excl"}."""
    company = db.get(CompanyProfile, 1)
    rules = vat_rules(company, filters.marketplace)
    from_gbp = gbp_converter(db, filters.currency, filters.end)
    from app.services.pnl_costs import PnlCosts
    costs = PnlCosts.load(db, filters.marketplace)
    skus = {s.id: s for s in db.scalars(select(Sku))}
    variants = {v.id: v for v in db.scalars(select(ProductVariant))}
    group_names = dict(db.execute(select(ProductGroup.id, ProductGroup.name)).all())
    unit = trend_unit(filters.start, filters.end)
    modes = {"incl": _Mode("incl", detail), "excl": _Mode("excl", detail)}
    buckets: dict[date, tuple[date, str]] = {}
    row_keys: dict[tuple, tuple] = {}

    def key_for(sku_id: int | None, seller_sku: str | None) -> tuple:
        """(key, label, name, image, variant id, mapped, group) for a SKU (memoised)."""
        memo = (sku_id, seller_sku)
        if memo in row_keys:
            return row_keys[memo]
        sku = skus.get(sku_id) if sku_id else None
        if sku is None and not seller_sku:
            found = (UNALLOCATED, ACCOUNT_LEVEL, "Subscription, storage and other costs not tied to a SKU", None, None, True, "")
        else:
            variant = variants.get(sku.master_variant_id) if sku and sku.master_variant_id else None
            group = group_names.get(variant.group_id, "") if variant is not None and variant.group_id else ""
            if filters.group == "master" and variant is not None:
                found = (f"m{variant.id}", variant.master_sku, variant.name, variant.display_image, variant.id, True, group)
            else:
                found = (f"s{sku.id}" if sku else f"x{seller_sku}", sku.seller_sku if sku else seller_sku,
                         (sku.title or "") if sku else "", sku.display_image if sku else None,
                         variant.id if variant else None, variant is not None, group)
        row_keys[memo] = found
        return found

    def row_for(m: _Mode, sku_id: int | None, seller_sku: str | None) -> Row:
        key, label, name, image, variant_id, mapped, group = key_for(sku_id, seller_sku)
        row = m.rows.get(key)
        if row is None:
            row = m.rows[key] = Row(key, label, name, image, variant_id, mapped=mapped, group=group)
        return row

    def bucket(m: _Mode, day: date) -> list:
        if day not in buckets:
            buckets[day] = _bucket(day, unit)
        start, label = buckets[day]
        return m.trend.setdefault(start, [label, ZERO, ZERO])

    E = AmazonFinancialEvent
    # One account at a time: its own marketplace's money only (never another's). Plain columns
    # (not ORM objects): a year is a few hundred thousand lines.
    query = (select(E.posted_date, E.category, E.charge_type, E.event_type, E.sku_id, E.seller_sku, E.quantity, E.amount,
                    E.currency, E.amount_gbp)
             .where(E.posted_date >= filters.start, E.posted_date <= filters.end, E.marketplace == filters.marketplace))
    last_sale: dict[str, date] = {}
    # Amazon Ads connected and loaded for the whole period: each SKU's own Sponsored Products
    # spend (and Sponsored Brands / Display as account-level ads) instead of the account's ad
    # charges shared out by revenue.
    from app.services import amazon_ads
    ads_api = amazon_ads.spend_by_sku(db, filters.marketplace, filters.start, filters.end)
    for event in db.execute(query):
        if ads_api is not None and (event.category == "advertising" or event.event_type == "ProductAdsPaymentEvent"):
            continue  # replaced by the Amazon Ads reports below
        category = event.category
        amount = Decimal(event.amount) if event.currency == filters.currency else \
            _cents(Decimal(event.amount_gbp) * from_gbp(event.posted_date))
        ads_vat = category == "tax" and event.event_type == "ProductAdsPaymentEvent"
        order_vat = category == "tax" and is_order_vat(event.event_type, event.charge_type)
        posted_category = category
        for m in modes.values():
            category = posted_category
            value = amount
            if m.mode == "excl" and category in FEES_WITH_VAT:
                value = _cents(amount / rules.fee_factor) if rules.fees else amount
            # Sales and refunds are posted without their VAT (its own Tax line, and in France the
            # same VAT withheld by Amazon): including VAT adds those lines back, excluding VAT
            # leaves them out.
            if category == "tax" and m.mode == "incl" and order_vat:
                category_now = "sales" if event.event_type == "ShipmentEvent" else "refund"
            elif category == "tax" and m.mode == "incl" and ads_vat:
                category_now = "advertising"
            else:
                category_now = category
            if detail:
                m.charge_types[category_now][event.charge_type] += value
            if category_now == "tax":
                continue  # passed through (paid over or reclaimed)
            row = row_for(m, event.sku_id, event.seller_sku)
            counted = category_now
            category = category_now
            row.categories[counted] += value
            b = bucket(m, event.posted_date) if detail else None
            if category in REVENUE:
                row.revenue += value
                if category == "sales" and event.quantity and posted_category == "sales":
                    row.units += event.quantity
                    if m.mode == "incl":
                        last_sale[filters.marketplace] = max(last_sale.get(filters.marketplace, event.posted_date), event.posted_date)
                    variant_id = skus[event.sku_id].master_variant_id if event.sku_id in skus else None
                    entry = costs.entry(variant_id, event.posted_date, m.mode)
                    if entry is None:
                        row.missing_cost_units += event.quantity
                    else:
                        cost = entry.unit_cost_gbp * event.quantity * from_gbp(event.posted_date)
                        row.cogs += cost
                        m.costs_used[row.key].add(entry)
                        if b:
                            b[2] -= cost
            elif category == "refund":
                row.refunds += value
                if event.quantity and event.charge_type == "Principal" and posted_category == "refund":
                    row.refunded_units += abs(event.quantity)
            elif category == "referral_fee":
                row.referral += value
            elif category == "fba_fee":
                row.fba += value
            elif category in STORAGE:
                row.storage += value
            elif category == "advertising" or ads_vat:
                row.ads += value
            else:
                row.other += value
            if b:
                if category in REVENUE:
                    b[1] += value
                b[2] += value

    # Storage costs entered by hand (GBP): account-level costs of the UK account, no VAT.
    manual = ZERO
    if filters.marketplace == "UK":
        by_day = manual_storage_by_day(db, filters.start, filters.end)
        manual = -_cents(sum(by_day.values(), ZERO))
        if manual:
            for m in modes.values():
                row = row_for(m, None, None)
                row.storage += manual
                row.categories["manual_storage"] += manual
                if detail:
                    for day, amount in by_day.items():
                        bucket(m, day)[2] -= amount

    if ads_api is not None:
        sku_ids = {}
        for sku in skus.values():
            sku_ids.setdefault(sku.seller_sku, sku.id)
        # Ads reports are excluding VAT; including VAT adds the UK VAT Amazon charges on them
        # (France: reverse charge, none).
        ads_vat = rules.fee_factor if rules.marketplace == "UK" and rules.fees else Decimal("1")
        for day, seller_sku, cost, ad_product in ads_api:
            for m in modes.values():
                value = -_cents(cost * (ads_vat if m.mode == "incl" else 1))
                row = row_for(m, sku_ids.get(seller_sku), seller_sku or None) if seller_sku else row_for(m, None, None)
                row.ads += value
                row.categories["advertising"] += value
                if detail:
                    m.charge_types["advertising"]["Amazon Ads: " + amazon_ads.AD_PRODUCT_NAMES.get(ad_product, ad_product)] += value
                    bucket(m, day)[2] += value

    reports = {}
    for m in modes.values():
        m.ads_from_api = ads_api is not None
        vat = _vat_factors(db, replace(filters, vat=m.mode))
        estimated = _add_estimates(db, filters, lambda sku_id, seller_sku, m=m: row_for(m, sku_id, seller_sku), last_sale, vat,
                                   costs, skus, m.costs_used, (lambda day, m=m: bucket(m, day)) if detail else None, from_gbp,
                                   m.mode, rules)
        reports[m.mode] = report = _finish(m, replace(filters, vat=m.mode), estimated, manual, unit, rules)
        # TACoS: each row's (and the total's) orders placed in the period, ads and organic.
        by_key: dict[str, list] = defaultdict(lambda: [ZERO, 0])
        for sku_id, (sales, orders) in ordered(db, filters, m.mode).items():
            sku = skus.get(sku_id)
            key = key_for(sku_id, sku.seller_sku if sku else None)[0]
            by_key[key][0] += sales
            by_key[key][1] += orders
        known = bool(by_key)
        for r in report.rows:
            r.ordered_sales, r.ordered_orders, r.ordered_known = _cents(by_key[r.key][0]), by_key[r.key][1], known
        report.total.ordered_known = known
        chosen = [k for k in by_key if not filters.skus or k in filters.skus]
        report.total.ordered_sales = _cents(sum((by_key[k][0] for k in chosen), ZERO))
        report.total.ordered_orders = sum(by_key[k][1] for k in chosen)
    return reports


# ---------------------------------------------------------------- the cache

CACHE_SECONDS = 600
CACHE_SIZE = 24
_cache: dict[tuple, tuple[tuple, float, dict[str, Report]]] = {}


def data_version(db: Session) -> tuple:
    """Changes whenever anything the report reads changes (money, sales, costs, shipments,
    settings): a cached report is only used while it's the same."""
    from app.amazon_ads_models import AmazonAdsConnection, AmazonAdsDaily
    from app.models import ManualProductCost, ProductCost, PurchaseOrder, Shipment, ShipmentLeg, StorageCost
    parts = (
        select(func.max(AmazonFinancialEvent.id)).scalar_subquery(),
        select(func.count(AmazonFinancialEvent.id)).scalar_subquery(),
        select(func.max(DailySales.id)).scalar_subquery(),
        select(func.max(AmazonFeeEstimate.fetched_at)).scalar_subquery(),
        select(func.max(AmazonFxRate.date)).scalar_subquery(),
        select(func.max(ProductCost.id)).scalar_subquery(),
        select(func.count(ProductCost.id)).scalar_subquery(),
        select(func.max(ProductCost.created_at)).scalar_subquery(),
        select(func.max(ManualProductCost.id)).scalar_subquery(),
        select(func.count(ManualProductCost.id)).scalar_subquery(),
        select(func.max(ManualProductCost.created_at)).scalar_subquery(),
        select(func.max(StorageCost.updated_at)).scalar_subquery(),
        select(func.max(AmazonAdsDaily.id)).scalar_subquery(),
        select(func.count(AmazonAdsDaily.id)).scalar_subquery(),
        select(func.max(AmazonAdsConnection.updated_at)).scalar_subquery(),
        select(func.max(Shipment.updated_at)).scalar_subquery(),
        select(func.max(ShipmentLeg.delivered_at)).scalar_subquery(),
        select(func.max(ShipmentLeg.received_at)).scalar_subquery(),
        select(func.max(PurchaseOrder.updated_at)).scalar_subquery(),
        select(func.max(ProductVariant.updated_at)).scalar_subquery(),
        select(func.max(Sku.id)).scalar_subquery(),
        select(func.max(CompanyProfile.updated_at)).scalar_subquery(),
    )
    return tuple(db.execute(select(*parts)).one())


def cached(db: Session, filters: Filters, detail: bool = True, now: float | None = None) -> dict[str, Report]:
    """build_both, kept for CACHE_SECONDS per filter combination while the data stays the same."""
    import time
    now = time.monotonic() if now is None else now
    key = (filters.start, filters.end, filters.marketplace, filters.skus, filters.group, detail)
    version = data_version(db)
    hit = _cache.get(key)
    if hit and hit[0] == version and now - hit[1] < CACHE_SECONDS:
        return hit[2]
    reports = build_both(db, filters, detail)
    if len(_cache) >= CACHE_SIZE:
        _cache.pop(min(_cache, key=lambda k: _cache[k][1]))
    _cache[key] = (version, now, reports)
    return reports


def clear_cache() -> None:
    _cache.clear()


def _allocate_ads(rows: dict[str, Row]) -> bool:
    """Sponsored Products charges Amazon posts for the whole account, shared out over the SKUs by
    their revenue, to the cent (labelled estimated: the Amazon Ads API gives each SKU's own spend).
    True if anything was shared out."""
    account = rows.get(UNALLOCATED)
    if account is None or not account.ads:
        return False
    selling = sorted((r for r in rows.values() if r.key != UNALLOCATED and r.revenue > 0), key=lambda r: (-r.revenue, r.key))
    revenue = sum((r.revenue for r in selling), ZERO)
    if not selling or revenue <= 0:
        return False
    spend, given = account.ads, ZERO
    for r in selling:
        share = _cents(spend * r.revenue / revenue)
        r.ads += share
        r.categories["advertising"] += share
        r.ads_estimated = True
        given += share
    selling[0].ads += spend - given  # the rounding, on the best seller
    selling[0].categories["advertising"] += spend - given
    account.categories["advertising"] -= spend
    account.ads = ZERO
    return True


def _finish(m: _Mode, filters: Filters, estimated: bool, manual: Decimal, unit: str, rules: VatRules) -> Report:
    for r in m.rows.values():
        for name in MONEY:
            setattr(r, name, _cents(getattr(r, name)))
    ads_estimated = False if m.ads_from_api else _allocate_ads(m.rows)
    account = m.rows.get(UNALLOCATED)
    if account is not None and not (account.revenue or account.fees or account.ads or account.refunds or account.units):
        del m.rows[UNALLOCATED]  # nothing left on it (its ads shared out)
    selected = [r for r in m.rows.values() if not filters.skus or r.key in filters.skus]
    total = Row("total", "Total")
    for r in selected:
        total.add(r)
    for name in MONEY:
        setattr(total, name, sum((getattr(r, name) for r in selected), ZERO))
    total.ads_estimated = any(r.ads_estimated for r in selected)
    detail = m.detail
    breakdown = [(c, label, total.categories.get(c, ZERO)) for c, label in CATEGORIES.items()
                 if c != "tax" and total.categories.get(c)] if detail else []
    if detail and total.categories.get("manual_storage"):
        breakdown.append(("manual_storage", "Storage costs entered by hand", total.categories["manual_storage"]))
    tax = sum((v for k, v in m.charge_types["tax"].items()), ZERO) if detail else ZERO
    if tax:
        breakdown.append(("tax", CATEGORIES["tax"], tax))
    trend_rows = [(label, revenue, net) for _, (label, revenue, net) in sorted(m.trend.items())] if detail else []
    return Report(filters, sorted(selected, key=lambda r: (r.key == UNALLOCATED, -r.revenue, r.label)), total, trend_rows, unit,
                  breakdown, {c: sorted(v.items()) for c, v in m.charge_types.items()}, estimated,
                  [r for r in selected if r.missing_cost],
                  {k: sorted(v, key=lambda c: (c.effective_from, c.unit_cost_gbp)) for k, v in m.costs_used.items()}, manual,
                  ads_estimated=ads_estimated, vat_notes=dict(rules.notes), vat_rules=rules, ads_from_api=m.ads_from_api)


def _add_estimates(db, filters, row_for, last_sale, vat, costs, skus, costs_used, bucket, from_gbp, mode="incl", rules=None) -> bool:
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
    fee_factor = rules.fee_factor if (rules is not None and mode == "excl") else Decimal("1")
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
            rate = rate / fee_factor  # treated like posted fees
            row.referral -= estimate.referral_fee * rate * sale.units
            row.fba -= estimate.fba_fee * rate * sale.units
            row.other -= estimate.other_fees * rate * sale.units
            row.categories["referral_fee"] -= estimate.referral_fee * rate * sale.units
            row.categories["fba_fee"] -= estimate.fba_fee * rate * sale.units
            row.categories["other_fee"] -= estimate.other_fees * rate * sale.units
        entry = costs.entry(sku.master_variant_id, sale.date, mode)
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
             ("Refunds", t.refunds, c.refunds if c else None, "money"),
             ("Ad spend", t.ads, c.ads if c else None, "money"),
             ("TACoS %", t.tacos, c.tacos if c else None, "percent"),
             ("COGS", t.cogs, c.cogs if c else None, "money"),
             ("Net profit", t.net, c.net if c else None, "money"),
             ("Margin %", t.margin, c.margin if c else None, "percent"),
             ("ROI %", t.roi, c.roi if c else None, "percent")]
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


@dataclass
class ModeCheck:
    """One settlement's money in one VAT mode: lines (label, amount) that add up to our total,
    against Amazon's payout."""
    mode: str
    lines: list[tuple[str, Decimal]]
    payout: Decimal | None  # None: the current period, not paid out yet
    money_lines: int = 0  # how many of our money lines are in its window (0: none synced for those dates)

    @property
    def total(self) -> Decimal:
        return sum((amount for _, amount in self.lines), ZERO)

    @property
    def difference(self) -> Decimal | None:
        return None if self.payout is None else self.payout - self.total

    @property
    def matched(self) -> bool:
        return self.difference is not None and abs(self.difference) <= Decimal("0.05")


def settlement_modes(db: Session, settlement: AmazonSettlement, company: CompanyProfile | None = None) -> dict[str, ModeCheck]:
    """A settlement reconciled including and excluding VAT: the same money lines (posted in its
    window, in its currency), shown the way each mode of the report shows them, with the VAT
    taken out as its own lines, so both add up to the same payout."""
    reserves = sum((Decimal(line.amount) for line in settlement.lines if line.is_reserve), ZERO)
    return window_modes(db, settlement.marketplace or "UK", settlement.currency, settlement.start_at, settlement.end_at,
                        Decimal(settlement.total_amount), reserves, company)


def current_period(db: Session, marketplace: str, now: datetime | None = None) -> tuple[datetime, datetime, str] | None:
    """The settlement period still open (Amazon pays it out at its end): from the end of the
    account's last settlement to now, (start, now, currency). None before any settlement."""
    now = now or datetime.now(UTC)
    last = db.scalar(select(AmazonSettlement).where(AmazonSettlement.marketplace == marketplace)
                     .order_by(AmazonSettlement.end_at.desc()).limit(1))
    if last is None:
        return None
    end_at = last.end_at if last.end_at.tzinfo else last.end_at.replace(tzinfo=UTC)
    return end_at, now, last.currency


def window_modes(db: Session, marketplace: str, currency: str, start_at: datetime, end_at: datetime, payout: Decimal | None,
                 reserves: Decimal = ZERO, company: CompanyProfile | None = None) -> dict[str, ModeCheck]:
    """Our money lines posted in [start_at, end_at) in `currency`, as both VAT modes show them
    (a settlement's window, or the current period's with no payout yet)."""
    company = company if company is not None else db.get(CompanyProfile, 1)
    rules = vat_rules(company, marketplace)
    E = AmazonFinancialEvent
    sums: dict[str, Decimal] = defaultdict(lambda: ZERO)
    lines = 0
    for category, event_type, charge_type, amount, n in db.execute(
            select(E.category, E.event_type, E.charge_type, func.sum(E.amount), func.count(E.id)).where(
                E.currency == currency, E.marketplace == marketplace, E.posted_at >= start_at, E.posted_at < end_at)
            .group_by(E.category, E.event_type, E.charge_type)):
        lines += n
        amount = Decimal(amount or 0)
        if category in REVENUE:
            sums["revenue"] += amount
        elif category == "refund":
            sums["refunds"] += amount
        elif category == "reimbursement":
            sums["reimbursements"] += amount
        elif category == "advertising":
            sums["ads"] += amount
        elif category == "tax" and event_type == "ProductAdsPaymentEvent":
            sums["ads_vat"] += amount
        elif category == "tax" and is_order_vat(event_type, charge_type):
            sums["sales_vat" if event_type == "ShipmentEvent" else "refund_vat"] += amount
        elif category == "tax":
            sums["tax"] += amount
        else:
            sums["fees"] += amount
    fees_ex = _cents(sums["fees"] / rules.fee_factor) if rules.fees else sums["fees"]
    incl = ModeCheck("incl", [
        ("Revenue including VAT (sales, shipping, gift wrap, promotions)", sums["revenue"] + sums["sales_vat"]),
        ("Refunds including VAT", sums["refunds"] + sums["refund_vat"]),
        ("Amazon fees", sums["fees"]), ("Reimbursements", sums["reimbursements"]), ("Ads, including VAT", sums["ads"] + sums["ads_vat"]),
        ("Other taxes Amazon posted", sums["tax"]), ("Reserve held / released", reserves)], payout, lines)
    excl = ModeCheck("excl", [
        ("Revenue excluding VAT (as Amazon posts it)", sums["revenue"]),
        ("VAT on sales (Tax lines" + (", less the VAT Amazon withheld" if marketplace == "FR" else "") + ")", sums["sales_vat"]),
        ("Refunds excluding VAT", sums["refunds"]), ("VAT on refunds", sums["refund_vat"]),
        ("Amazon fees excluding VAT", fees_ex), ("VAT on fees", sums["fees"] - fees_ex),
        ("Reimbursements", sums["reimbursements"]), ("Ads excluding VAT", sums["ads"]), ("VAT on ads", sums["ads_vat"]),
        ("Other taxes Amazon posted", sums["tax"]), ("Reserve held / released", reserves)], payout, lines)
    return {"incl": incl, "excl": excl}


def vat_checks(db: Session, marketplace: str, start: date, end: date) -> dict[str, object]:
    """What the money itself says about VAT (docs/GUIDE.md lists the questions it settles):
    whether orders carry their own Tax lines, whether Amazon withholds VAT (marketplace
    facilitator), and the referral fee as a share of the product price (15% = no VAT on fees,
    18% = 15% + 20% VAT)."""
    E = AmazonFinancialEvent
    base = (E.marketplace == marketplace, E.posted_date >= start, E.posted_date <= end)

    def total(*conditions) -> Decimal:
        return Decimal(db.scalar(select(func.coalesce(func.sum(E.amount), 0)).where(*base, *conditions)) or 0)

    def count(*conditions) -> int:
        return db.scalar(select(func.count(E.id)).where(*base, *conditions)) or 0

    principal = total(E.category == "sales", E.charge_type == "Principal", E.event_type == "ShipmentEvent")
    commission = total(E.category == "referral_fee", E.charge_type == "Commission", E.event_type == "ShipmentEvent")
    withheld = E.charge_type.like("MarketplaceFacilitator%")
    return {
        "order_tax_lines": count(E.category == "tax", E.charge_type.in_(("Tax", "ShippingTax")), E.event_type == "ShipmentEvent"),
        "order_tax": total(E.category == "tax", E.charge_type.in_(("Tax", "ShippingTax")), E.event_type == "ShipmentEvent"),
        "withheld_lines": count(withheld),
        "withheld_on_sales": total(withheld, E.event_type == "ShipmentEvent"),
        "withheld_on_refunds": total(withheld, E.event_type == "RefundEvent"),
        "principal": principal,
        "referral_share": (-commission / principal * 100).quantize(Decimal("0.1")) if principal else None,
        "ads_vat": total(E.category == "tax", E.event_type == "ProductAdsPaymentEvent"),
    }


def last_settlements(db: Session, marketplace: str = "UK", count: int = 2, now: datetime | None = None) -> list[AmazonSettlement]:
    """The last `count` complete settlement periods (ended, paid out or due) for a marketplace,
    those with orders in them first (a settlement of a few fees only is a poor check)."""
    now = now or datetime.now(UTC)
    with_orders = select(AmazonSettlementLine.id).where(AmazonSettlementLine.settlement_id == AmazonSettlement.id,
                                                       AmazonSettlementLine.transaction_type == "Order").exists()
    return list(db.scalars(select(AmazonSettlement).where(AmazonSettlement.marketplace == marketplace,
                                                          AmazonSettlement.end_at <= now)
                           .order_by(with_orders.desc(), AmazonSettlement.end_at.desc()).limit(count)))
