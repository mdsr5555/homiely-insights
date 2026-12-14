"""Reports (main menu): Amazon reports (nine tabs), eBay and TikTok Shop reports, and Product
costs. Each Amazon report tab has its own permission (Access Management → Roles & permissions)."""
import csv
import io
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.config import get_settings
from app.db import get_db
from app.amazon_finance_models import AmazonSettlement
from app.models import CompanyProfile, ProductVariant, StorageCost, User
from app.services import dates, pnl, product_costs
from app.services.accounts import amazon_report_tabs, reports_start
from app.services.permissions import AMAZON_REPORT_PERMISSIONS
from app.services.sales import local_today
from app.templating import flash, templates

# Each page checks its own permission: every Amazon report tab has one (permissions.AMAZON_REPORT_PERMISSIONS),
# Profit & Loss's pages and Product costs reports.pl.view, eBay reports reports.ebay.view.
router = APIRouter(prefix="/reports")
PL = [Depends(require("reports.pl.view"))]

AMAZON_TABS = {
    "profit-loss": ("Profit & Loss", "Revenue, Amazon fees, refunds, ads, product costs and net profit, by SKU."),
    "sales-traffic": ("Sales & Traffic", "Sessions, page views, conversion and Buy Box share per ASIN, by day."),
    "inventory-health": ("Inventory Health", "Stock age, excess and stranded inventory, and storage fees ahead."),
    "lost-damaged": ("Lost & Damaged", "Units Amazon lost or damaged, and whether you were reimbursed."),
    "advertising": ("Advertising", "Spend, sales, ACoS and ROAS by campaign and SKU."),
    "search-brand": ("Search & Brand", "Search terms, impressions and click share from Brand Analytics."),
    "ranking": ("Ranking", "Each product's Amazon Best Sellers Rank, its history and why it moved."),
    "returns-quality": ("Returns & Quality", "Return rates, reasons and customer feedback by SKU."),
    "listing-health": ("Listing Health", "Suppressed or inactive listings, missing details and policy issues."),
}
CHANNELS = {"ebay": "eBay reports", "tiktok": "TikTok Shop reports"}
EXPORT_COLUMNS = [("label", "SKU"), ("name", "Product"), ("units", "Units"), ("revenue", "Revenue"),
                  ("referral", "Referral fees"), ("fba", "FBA fees"), ("storage", "Storage fees"), ("other", "Other fees"),
                  ("refunds", "Refunds"), ("ads", "Ads"), ("cogs", "COGS"), ("net", "Net profit"), ("margin", "Margin %"),
                  ("roi", "ROI %"), ("per_unit", "Profit per unit")]


@router.get("")
def reports_home(user: User = Depends(current_user)):
    """The first report this user may see."""
    start = reports_start(user)
    if start is None:
        raise HTTPException(status_code=403, detail="Not allowed")
    return RedirectResponse(start, status_code=303)


@router.get("/amazon")
def amazon_home(user: User = Depends(current_user)):
    """The first Amazon report tab this user may see."""
    tabs = amazon_report_tabs(user)
    if not tabs:
        raise HTTPException(status_code=403, detail="Not allowed")
    return RedirectResponse(f"/reports/amazon/{tabs[0]}", status_code=303)


def read_filters(request: Request) -> tuple[pnl.Filters, dict, list[str]]:
    """The filters from the address (so every view can be bookmarked), and any problems."""
    q = request.query_params
    errors = []
    period = q.get("period", "30d") if q.get("period") in pnl.PERIODS else "30d"
    start = end = None
    if period == "custom":
        try:
            start = dates.parse(q.get("start"), "start date", required=True)
            end = dates.parse(q.get("end"), "end date", required=True)
        except dates.DateError as exc:
            errors.append(str(exc))
            period = "30d"
    first, last = pnl.period_range(period, local_today(), start, end)
    choice = lambda name, allowed, default: q.get(name) if q.get(name) in allowed else default  # noqa: E731
    filters = pnl.Filters(
        start=first, end=last,
        marketplace=choice("marketplace", tuple(pnl.ACCOUNTS), "UK"),
        skus=tuple(dict.fromkeys(s for s in q.getlist("sku") if s)),
        compare=q.get("compare", "on") != "off",
        # Profit & Loss is always excluding VAT (VAT is reclaimed or paid over, so it isn't profit);
        # an old bookmark's vat=incl is ignored. Only the payout reconciliation is including VAT.
        vat="excl",
    )
    values = {"period": period, "start": dates.fmt(first), "end": dates.fmt(last), "marketplace": filters.marketplace,
              "compare": "on" if filters.compare else "off", "vat": filters.vat, "sku": list(filters.skus)}
    return filters, values, errors


def query_string(values: dict, **changes) -> str:
    merged = {**values, **changes}
    pairs = [(k, v) for k, v in merged.items() if k != "sku" and v not in (None, "")]
    pairs += [("sku", s) for s in merged.get("sku") or []]
    if merged.get("period") != "custom":
        pairs = [(k, v) for k, v in pairs if k not in ("start", "end")]
    return urlencode(pairs)


# The ⓘ on each column of the Profit & Loss table, and on each KPI card. Every figure is
# excluding VAT, so each one says how its VAT is treated.
VAT_FEES = ("Amazon charges 20% UK VAT on every fee, for both accounts (since August 2024 it invoices Amazon France's "
            "fees from its UK branch too). Amazon posts the fees including it; you reclaim it in the VAT return, so it's "
            "taken out here (÷ 1.2).")
COLUMN_INFO = {
    "label": "The master product (or an Amazon SKU not linked to one), with its picture and name. Open it for its own page.",
    "group": "The master product's product group (Products → Master products).",
    "units": "Units sold in the period (estimated ones included, marked est.); refunded units aren't taken off.",
    "revenue": "Excluding VAT. Product price + shipping + gift wrap − promotions, without the VAT buyers paid: Amazon "
               "posts the VAT as its own line, and it is paid over to HMRC, so it isn't income. Amazon France: Amazon "
               "collects and pays the French VAT itself (deemed supplier), so there is none in these figures.",
    "referral": "Excluding VAT. Amazon's referral fees (its commission on each sale), net of the part it gives back on "
                "refunds. " + VAT_FEES,
    "fba": "Excluding VAT. Fulfilment by Amazon fees: picking, packing and delivering each order. " + VAT_FEES,
    "storage": "Excluding VAT. Amazon's monthly and aged-inventory storage fees for this SKU (storage entered by hand is an "
               "account-level cost). " + VAT_FEES,
    "other": "Excluding VAT. Every other Amazon fee for this SKU (closing, digital services, refund administration, inbound "
             "placement, removal…), less reimbursements for lost or damaged stock (no VAT on reimbursements). " + VAT_FEES,
    "refunds": "Excluding VAT. Money returned to buyers (net of the fees Amazon gives back, which are under the fees), "
               "without the VAT on it: Amazon takes that VAT back as its own line, and it comes off the VAT you pay over.",
    "ads": "Excluding VAT. Sponsored Products spend for this SKU (Sponsored Brands and Display aren't for one SKU: they're in "
           "Account-level costs). Amazon Ads invoices UK ads at 20% VAT on top, which you reclaim, so it's left out; "
           "Amazon France ads are reverse-charged. Until Amazon Ads is connected, the account's ad charges are shared over "
           "the SKUs by their revenue (estimated); once connected, each SKU's own spend.",
    "unit_cost": "Excluding VAT. The product cost per unit used for this period's sales (an average when it changed). The "
                 "import VAT paid on stock is reclaimed, so it isn't a cost. Click to see the last 5 landed costs and choose "
                 "one, or type one (super admins).",
    "cogs": "Excluding VAT. Cost of goods sold: each unit sold × the product cost valid on the sale's day (Products → Product "
            "cost: the landed cost of stock that had arrived by then, without the import VAT, which is reclaimed; else "
            "Missing product costs).",
    "net": "Net profit, excluding VAT: revenue + fees + refunds + ads − COGS (fees, refunds and ads are negative). VAT isn't "
           "profit or cost: what buyers pay is paid over, what Amazon and suppliers charge is reclaimed.",
    "margin": "Net profit ÷ revenue.",
    "tacos": "TACoS: this SKU's ad spend ÷ its sales ordered in the period (every order placed, ads and organic, as Seller "
             "Central's Sales dashboard counts them). Lower is better.",
    "roi": "Return on investment: net profit ÷ (COGS + ad spend). \"–\" only when there's no cost at all.",
    "per_unit": "Net profit ÷ units sold.",
}
KPI_INFO = {
    "Revenue": COLUMN_INFO["revenue"], "Units sold": COLUMN_INFO["units"],
    "Amazon fees": "Excluding VAT. Every Amazon fee (referral, FBA, storage, other, account-level such as the "
                   "subscription), less reimbursements. " + VAT_FEES,
    "Refunds": COLUMN_INFO["refunds"],
    "Ad spend": "Excluding VAT. Every ad cost of the account: Sponsored Products, Sponsored Brands and Sponsored Display. "
                "Amazon Ads invoices UK ads at 20% VAT on top (so the invoice is 1.2 × this), which you reclaim; Amazon "
                "France ads are reverse-charged. The Breakdown → Advertising shows each.",
    "TACoS %": "Total advertising cost of sale: ad spend ÷ total sales, both excluding VAT. Total sales are every order "
               "placed in the period, ads and organic, the same as Seller Central's Sales dashboard (\"Ordered product "
               "sales\"), dated like the ad sales; Revenue is what Amazon has posted so far, which lags. Lower is better. ACoS on the Advertising tab counts only the sales Amazon gives to the ads, measured as Seller "
               "Central does (ad sales including VAT).",
    "COGS": COLUMN_INFO["cogs"],
    "Net profit": "Excluding VAT: revenue + fees + refunds + ads − COGS, account-level costs included. VAT isn't profit or "
                  "cost: what buyers pay is paid over, what Amazon and suppliers charge is reclaimed.",
    "Margin %": COLUMN_INFO["margin"], "ROI %": COLUMN_INFO["roi"],
}
SORTS = {"revenue-desc": "Revenue, highest first", "revenue-asc": "Revenue, lowest first",
         "units-desc": "Units, most first", "units-asc": "Units, fewest first",
         "net-desc": "Profit, highest first", "net-asc": "Profit, lowest first",
         "roi-desc": "ROI, highest first", "roi-asc": "ROI, lowest first",
         "group-asc": "Product group, A–Z", "group-desc": "Product group, Z–A",
         "label-asc": "Name, A–Z", "label-desc": "Name, Z–A"}
PAGE_SIZE = 50


def _reports(db: Session, filters: pnl.Filters):
    """Both VAT modes (cached per filter combination), the comparison period's, and every row of
    the period for the SKU picker."""
    both = pnl.cached(db, filters)
    comparison_range = pnl.compare_range(filters.start, filters.end)
    comparison = (pnl.cached(db, replace(filters, start=comparison_range[0], end=comparison_range[1]), detail=False)
                  if filters.compare else None)
    options = both["incl"].rows if not filters.skus else pnl.cached(db, replace(filters, skus=()), detail=False)["incl"].rows
    return both, comparison, comparison_range, options


def chart_data(report: pnl.Report) -> dict:
    account = pnl.account_level(report)
    return {"waterfall": [[label, float(value)] for label, value in pnl.waterfall(report.total, account)],
            "trend": [[label, float(revenue), float(net)] for label, revenue, net in report.trend], "unit": report.trend_unit}


# The cost pop-up's landed costs: Amazon UK's report, stock landed at Private UK or Amazon UK;
# Amazon France's, at Amazon FR only.
POPUP_DESTINATIONS = {"UK": ("private_uk", "amazon_uk"), "FR": ("amazon_fr",)}


def cost_prices(db: Session, variant_ids: set[int], marketplace: str) -> dict[int, list[dict]]:
    """The cost pop-up: each product's last 5 landed costs (Products → Product cost) for the
    account's destinations (POPUP_DESTINATIONS), newest first, excl. and incl. VAT, each tagged
    with where its stock went."""
    from app.services import ebay_reports
    if not variant_ids:
        return {}
    everything = ebay_reports.all_landed_entries(db)
    wanted = POPUP_DESTINATIONS.get(marketplace, ("private_uk", "amazon_uk"))
    found = {}
    for variant_id in variant_ids:
        entries = sorted((e for e in everything.get(variant_id, []) if e.destination in wanted), key=lambda e: (e.day, e.key),
                         reverse=True)[:5]
        found[variant_id] = [{"key": e.key, "when": e.when, "ex": f"{e.ex:.2f}", "inc": f"{e.inc:.2f}", "source": e.source,
                              "status": "arrived" if e.arrived else (e.status or "on its way"),
                              "where": ebay_reports.DESTINATION_NAMES.get(e.destination, e.destination), "destination": e.destination}
                             for e in entries]
    return found


def amazon_tab(tab: str, request: Request, db: Session):
    """One Amazon report tab (its route, with its permission, is added below the functions)."""
    context = {"tabs": AMAZON_TABS, "tab": tab}
    if tab == "advertising":
        return advertising(request, db, context)
    if tab == "inventory-health":
        return inventory_health_tab(request, db, context)
    if tab == "search-brand":
        return search_brand_tab(request, db, context)
    if tab == "ranking":
        return ranking_tab(request, db, context)
    if tab == "sales-traffic":
        return sales_traffic_tab(request, db, context)
    if tab == "listing-health":
        return listing_health_tab(request, db, context)
    if tab == "lost-damaged":
        return lost_damaged_tab(request, db, context)
    if tab == "returns-quality":
        return returns_quality_tab(request, db, context)
    if tab != "profit-loss":
        return templates.TemplateResponse(request, "reports_amazon.html", context)
    filters, values, errors = read_filters(request)
    both, comparison, comparison_range, options = _reports(db, filters)
    report = both[filters.vat]
    company = db.get(CompanyProfile, 1)
    # The payouts panel: a settlement chosen from the account's (default: the latest with orders),
    # or the current period that Amazon hasn't paid out yet.
    choices = list(db.scalars(select(AmazonSettlement).where(AmazonSettlement.marketplace == filters.marketplace)
                              .order_by(AmazonSettlement.end_at.desc()).limit(26)))
    asked = request.query_params.get("settlement", "")
    current = pnl.current_period(db, filters.marketplace)
    if asked == "current" and current:
        latest, chosen_modes = [], pnl.window_modes(db, filters.marketplace, current[2], current[0], current[1], None)
    else:
        latest = [c for c in choices if c.settlement_id == asked] or pnl.last_settlements(db, filters.marketplace, 1)
        chosen_modes = pnl.settlement_modes(db, latest[0], company) if latest else None
    variant_ids = {r.variant_id for r in both["incl"].rows if r.variant_id}
    reconciliation = pnl.reconcile(db, filters.start, filters.end, filters.marketplace)
    # A payout that doesn't match: where the difference is, by kind, and the orders paid in another period.
    checks = {rec.settlement.settlement_id: pnl.settlement_check(db, rec.settlement) for rec in reconciliation if not rec.matched}
    sort = request.query_params.get("sort") if request.query_params.get("sort") in SORTS else "revenue-desc"
    context.update({
        "report": report, "both": both, "excl_rows": {r.key: r for r in both["excl"].rows},
        "comparison": comparison[filters.vat] if comparison else None, "comparison_range": comparison_range,
        "kpis": {m: pnl.kpis(both[m], comparison[m] if comparison else None) for m in ("incl", "excl")},
        "account_costs": {m: sum(pnl.account_level(both[m]), Decimal("0")) for m in ("incl", "excl")}, "accounts": pnl.ACCOUNTS,
        "currency": filters.currency, "currency_symbol": filters.symbol,
        "reconciliation": reconciliation, "checks": checks, "kinds": pnl.KINDS, "kind_labels": pnl.KIND_LABELS,
        "compare_days": (filters.end - filters.start).days + 1,
        "settlement": latest[0] if latest else None, "settlement_choices": choices, "current_period": current,
        "syncs_scheduled": get_settings().syncs_scheduled,
        "settlement_asked": "current" if asked == "current" and current else (latest[0].settlement_id if latest else ""),
        "settlement_modes": chosen_modes,
        "last_synced": pnl.last_synced(db), "v": values, "errors": errors, "periods": pnl.PERIODS,
        "options": [r for r in options if r.key != pnl.UNALLOCATED], "query": query_string(values),
        "query_string": query_string, "vat_registered": company.vat_registered if company else True,
        "ads_loaded_from": _ads_loaded_from(db, filters, report),
        "storage_months": storage_months(db, filters.start, filters.end),
        "column_info": COLUMN_INFO, "kpi_info": KPI_INFO, "sorts": SORTS, "sort": sort, "page_size": PAGE_SIZE,
        "prices": cost_prices(db, variant_ids, filters.marketplace),
    })
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def _ads_loaded_from(db: Session, filters, report):
    """When Amazon Ads is connected but not loaded back to the period's start: the first day it has
    (Profit & Loss then takes the ad charges in Amazon's payouts, which may be none), else None."""
    from app.services import amazon_ads
    if report.ads_from_api or not amazon_ads.connected(db):
        return None
    profile = amazon_ads.profile_for(db, filters.marketplace)
    return profile.synced_from if profile is not None and profile.synced_from else None


def advertising(request: Request, db: Session, context: dict):
    """Amazon reports → Advertising: whether Amazon Ads is connected (managed on Connected accounts),
    and the figures."""
    from app.services import amazon_ads
    filters, values, errors = read_filters(request)
    summary = amazon_ads.summary(db, filters.marketplace, filters.start, filters.end) if amazon_ads.connected(db) else None
    # TACoS: ad spend ÷ total sales, both excluding VAT: every order placed in the period, ads and
    # organic (the orders report, as Seller Central's Sales dashboard), so it matches Profit & Loss's
    # TACoS. The account's sales for the total, each ad type and campaign; a SKU's own for a SKU.
    revenue = revenue_incl = tacos = total_orders = None
    if summary:
        from app.models import Sku
        placed = pnl.ordered(db, filters, "excl")
        revenue = pnl._cents(sum((sales for sales, _ in placed.values()), Decimal(0)))
        revenue_incl = pnl._cents(sum((sales for sales, _ in pnl.ordered(db, filters, "incl").values()), Decimal(0)))
        total_orders = sum(orders for _, orders in placed.values())
        names = dict(db.execute(select(Sku.id, Sku.seller_sku)).all())
        by_sku: dict[str, tuple[Decimal, int]] = {}
        for sku_id, (sales, orders) in placed.items():
            was = by_sku.get(names.get(sku_id), (Decimal(0), 0))
            by_sku[names.get(sku_id)] = (was[0] + sales, was[1] + orders)
        for m in (summary.total, *summary.by_product, *summary.by_campaign):
            m.revenue, m.total_orders = revenue, total_orders
        for m in summary.by_sku:
            sales, orders = by_sku.get(m.label, (Decimal(0), 0))
            m.revenue, m.total_orders = pnl._cents(sales), orders
        tacos = summary.total.tacos
    context.update({
        "ads_configured": amazon_ads.configured(), "ads_connection": amazon_ads.connection(db), "ads_connected": amazon_ads.connected(db),
        "ads_profiles": amazon_ads.profiles(db), "ads": summary, "ads_names": amazon_ads.AD_PRODUCT_NAMES,
        "ads_pending": amazon_ads.pending_reports(db) if amazon_ads.connected(db) else [],
        "ads_revenue": revenue, "ads_tacos": tacos, "ads_total_orders": total_orders,
        "ads_revenue_incl": revenue_incl,
        "v": values, "errors": errors, "periods": pnl.PERIODS, "accounts": pnl.ACCOUNTS, "currency_symbol": pnl.SYMBOLS.get(
            summary.currency if summary else filters.currency, "£"),
    })
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def inventory_health_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Inventory Health: the stock at Amazon, what it costs and what to do about it
    (app/services/inventory_health.py), for one account (UK or FR), from the latest daily report."""
    from app.services import inventory_health
    marketplace = request.query_params.get("marketplace")
    marketplace = marketplace if marketplace in pnl.ACCOUNTS else "UK"
    context.update({"health": inventory_health.page_data(db, marketplace, local_today()), "accounts": pnl.ACCOUNTS,
                    "v": {"marketplace": marketplace}, "health_currency": pnl.SYMBOLS.get(pnl.ACCOUNT_CURRENCY.get(marketplace, "GBP"), "£"),
                    "storage_categories": inventory_health.STORAGE_CATEGORIES})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def sales_traffic_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Sales & Traffic: sessions, conversion and Buy Box from Amazon's Sales and
    Traffic report (app/services/sales_traffic.py), for one account and 7, 30 or 90 days."""
    from app.services import sales_traffic
    q = request.query_params
    marketplace = q.get("marketplace") if q.get("marketplace") in pnl.ACCOUNTS else "UK"
    days = int(q.get("days")) if q.get("days") in ("7", "30", "90") else 30
    data = sales_traffic.page_data(db, marketplace, days)
    context.update({"traffic": data, "accounts": pnl.ACCOUNTS, "traffic_periods": sales_traffic.PERIODS,
                    "v": {"marketplace": marketplace, "days": days},
                    "traffic_chart": sales_traffic.chart_svg(data.get("chart") or []),
                    "change_pct": sales_traffic.change, "change_pts": sales_traffic.points,
                    "traffic_symbol": pnl.SYMBOLS.get(data.get("currency") or pnl.ACCOUNT_CURRENCY.get(marketplace, "GBP"), "£")})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def _lost_damaged_filters(request: Request) -> tuple[str, int]:
    q = request.query_params
    marketplace = q.get("marketplace") if q.get("marketplace") in pnl.ACCOUNTS else "UK"
    from app.services import lost_damaged
    days = int(q.get("days")) if (q.get("days") or "").isdigit() and int(q.get("days")) in lost_damaged.PERIODS else 90
    return marketplace, days


def lost_damaged_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Lost & Damaged: units Amazon lost or damaged, what it paid back and what it
    still owes (app/services/lost_damaged.py), for one account and period."""
    from app.services import lost_damaged
    marketplace, days = _lost_damaged_filters(request)
    context.update({"loss": lost_damaged.page_data(db, marketplace, local_today(), days), "accounts": pnl.ACCOUNTS,
                    "loss_periods": lost_damaged.PERIODS, "v": {"marketplace": marketplace, "days": days},
                    "loss_symbol": pnl.SYMBOLS.get(pnl.ACCOUNT_CURRENCY.get(marketplace, "GBP"), "£"),
                    "loss_reason": lost_damaged.reason_label, "loss_kind": lost_damaged.reason_kind,
                    "loss_kinds": lost_damaged.KIND_NAMES, "paid_reason": lost_damaged.reimbursement_label,
                    "claim_days": lost_damaged.CLAIM_DAYS, "auto_days": lost_damaged.AUTO_DAYS})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def _csv_response(head: list[str], rows: list[list], name: str) -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(head)
    writer.writerows(rows)
    return Response(out.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/amazon/lost-damaged/export.csv", dependencies=[Depends(require("reports.lost_damaged.view"))])
def lost_damaged_export(request: Request, kind: str = "skus", db: Session = Depends(get_db)):
    from app.services import lost_damaged
    marketplace, days = _lost_damaged_filters(request)
    data = lost_damaged.page_data(db, marketplace, local_today(), days)
    kind = kind if kind in ("skus", "claims", "reimbursements") else "skus"
    if data.get("empty"):
        head, rows = lost_damaged.csv_rows({"by_sku": [], "all_claims": [], "all_reimbursements": [], "names": {}}, kind)
    else:
        head, rows = lost_damaged.csv_rows(data, kind)
    names = {"skus": "by SKU", "claims": "owed", "reimbursements": "reimbursements"}
    return _csv_response(head, rows, f"Lost and damaged {marketplace} {names[kind]} {local_today().isoformat()}.csv")


def _returns_quality_filters(request: Request) -> tuple[str, list[str], int]:
    from app.services import returns, returns_quality
    q = request.query_params
    marketplaces = get_settings().returns_marketplace_list
    market = q.get("market") or ""
    chosen = returns.chosen_markets(market, marketplaces)
    market = returns.ALL_MARKETS if market == returns.ALL_MARKETS and len(marketplaces) > 1 else chosen[0] if chosen else "UK"
    days = int(q.get("days")) if (q.get("days") or "").isdigit() and int(q.get("days")) in returns_quality.PERIODS else 90
    return market, chosen, days


def returns_quality_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Returns & Quality: return rates by product against sales and the period
    before, and whether the returns point at the product (app/services/returns_quality.py)."""
    from app.services import returns, returns_quality
    market, chosen, days = _returns_quality_filters(request)
    markets = {m: returns.MARKET_NAMES.get(m, m) for m in get_settings().returns_marketplace_list}
    if len(markets) > 1:
        markets[returns.ALL_MARKETS] = "Amazon " + " + ".join(n.removeprefix("Amazon ") for n in markets.values())
    context.update({"quality": returns_quality.page_data(db, local_today(), chosen, days), "quality_markets": markets,
                    "quality_periods": returns_quality.PERIODS, "quality_groups": returns_quality.GROUPS,
                    "quality_group": returns_quality.reason_group, "return_reason": returns.reason_label,
                    "return_condition": returns.disposition_label, "high_rate": returns_quality.HIGH_RATE,
                    "quality_rate": returns_quality.QUALITY_RATE, "v": {"market": market, "days": days},
                    "returns_synced_at": returns.synced_at(db)})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


@router.get("/amazon/returns-quality/export.csv", dependencies=[Depends(require("reports.returns_quality.view"))])
def returns_quality_export(request: Request, db: Session = Depends(get_db)):
    from app.services import returns_quality
    market, chosen, days = _returns_quality_filters(request)
    head, rows = returns_quality.csv_rows(returns_quality.page_data(db, local_today(), chosen, days))
    return _csv_response(head, rows, f"Returns and quality {market} {local_today().isoformat()}.csv")


@router.post("/amazon/listing-health/suggest")
def listing_health_suggest(request: Request, marketplace: str = Form(...), sku: str = Form(...), db: Session = Depends(get_db),
                           user: User = Depends(require("reports.listing_health.view"))):
    """Listing Health → Suggest with Claude, for one listing: the suggestion (or why not) as the
    piece of the page that shows it."""
    from app.services import listing_ai
    if marketplace not in pnl.ACCOUNTS:
        raise HTTPException(status_code=404)
    try:
        row = listing_ai.suggest(db, marketplace, sku.strip()[:200], user.name or user.email, local_today())
        db.commit()
        context = {"row": row, "s": listing_ai.parsed(row), "error": None}
    except listing_ai.Unavailable as exc:
        db.rollback()
        context = {"row": None, "s": None, "error": str(exc)}
    return templates.TemplateResponse(request, "_listing_suggestion.html", context)


def listing_health_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Listing Health: is each listing buyable, Amazon's issues, content and how it
    sells (app/services/listing_health.py), for one account."""
    from app.services import listing_ai, listing_health
    marketplace = request.query_params.get("marketplace")
    marketplace = marketplace if marketplace in pnl.ACCOUNTS else "UK"
    data = listing_health.page_data(db, marketplace, local_today())
    suggestions = listing_ai.latest(db, marketplace, [x.row.seller_sku for x in data.get("listings") or []])
    context.update({"lh": data, "accounts": pnl.ACCOUNTS,
                    "lh_suggestions": {sku: (row, listing_ai.parsed(row)) for sku, row in suggestions.items()},
                    "lh_ai": {"ready": listing_ai.configured(), "spent": listing_ai.spent_this_month(db), "cap": listing_ai.budget()},
                    "v": {"marketplace": marketplace}, "lh_good": listing_health.GOOD_SCORE, "lh_days": listing_health.SALES_DAYS,
                    "lh_symbol": pnl.SYMBOLS.get(pnl.ACCOUNT_CURRENCY.get(marketplace, "GBP"), "£")})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def ranking_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Ranking: each product's Best Sellers Rank, its history and hints on why it
    moved (app/services/ranking.py), for one account (UK or FR)."""
    from app.services import ranking
    marketplace = request.query_params.get("marketplace")
    marketplace = marketplace if marketplace in pnl.ACCOUNTS else "UK"
    symbol = pnl.SYMBOLS.get(pnl.ACCOUNT_CURRENCY.get(marketplace, "GBP"), "£")
    context.update({"ranks": ranking.page_data(db, marketplace, local_today(), symbol), "accounts": pnl.ACCOUNTS,
                    "v": {"marketplace": marketplace}, "rank_history": ranking.HISTORY, "rank_top": ranking.TOP,
                    "rank_hint_days": ranking.HINT_DAYS})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


def search_brand_tab(request: Request, db: Session, context: dict):
    """Amazon reports → Search & Brand: Homiely's share of each step of Amazon search (Brand
    Analytics), what shoppers typed that showed the ads, and what to do (app/services/search_brand.py)."""
    from app.services import search_brand
    q = request.query_params
    marketplace = q.get("marketplace") if q.get("marketplace") in pnl.ACCOUNTS else "UK"
    weeks = int(q.get("weeks")) if q.get("weeks") in ("1", "4", "13") else 4
    asin = (q.get("asin") or "").strip().upper()[:20] or None
    find = (q.get("q") or "").strip()[:100]
    data = search_brand.page_data(db, marketplace, weeks, asin, find)
    context.update({"search": data, "accounts": pnl.ACCOUNTS, "search_periods": search_brand.PERIODS,
                    "v": {"marketplace": marketplace, "weeks": weeks, "asin": asin or "", "q": find},
                    "search_symbol": pnl.SYMBOLS.get(data.get("currency") or pnl.ACCOUNT_CURRENCY.get(marketplace, "GBP"), "£"),
                    "thresholds": {"low": search_brand.LOW_IMPRESSION_SHARE, "leak": int(search_brand.LEAK_RATIO * 100),
                                   "strong": search_brand.STRONG_PURCHASE_SHARE}})
    return templates.TemplateResponse(request, "reports_amazon.html", context)


@router.get("/amazon/profit-loss/charts.json", dependencies=PL)
def pnl_charts(request: Request, db: Session = Depends(get_db)):
    """The charts, both VAT modes, loaded after the page (from the same cached reports)."""
    from fastapi.responses import JSONResponse
    filters, _, _ = read_filters(request)
    both = pnl.cached(db, filters)
    return JSONResponse({m: chart_data(both[m]) for m in ("incl", "excl")} | {"symbol": filters.symbol})


@router.post("/amazon/profit-loss/cost", dependencies=PL)
def pnl_cost(request: Request, variant_id: int = Form(...), start: str = Form(""), vat: str = Form("incl"), entry: str = Form(""),
             value: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require("product_costs.edit"))):
    """The cost pop-up: a product's cost from the report's first day (Reports → Product costs),
    one of its last 5 landed costs or an amount typed in the VAT mode shown (kept excluding VAT:
    a typed amount including VAT loses the VAT rate of the product's latest order)."""
    from fastapi.responses import JSONResponse
    from app.services import ebay_reports, landed_cost
    variant = db.get(ProductVariant, variant_id)
    if variant is None:
        raise HTTPException(status_code=404)
    try:
        if entry:
            found = next((e for e in ebay_reports.all_landed_entries(db).get(variant.id, []) if e.key == entry), None)
            if found is None:
                raise product_costs.CostError("That cost isn't one of the product's costs any more: choose again.")
            ex, note = found.ex, f"Chosen on Profit & Loss: {found.source}"
        else:
            typed = product_costs.parse_cost(value)
            rate = landed_cost.product_vat_rates(db).get(variant.id)
            ex = landed_cost.cents(typed / (1 + rate)) if vat == "incl" and rate else typed
            note = f"Typed on Profit & Loss: £{typed:,.2f} {'incl.' if vat == 'incl' else 'excl.'} VAT" + \
                (f" (VAT {rate * 100:.0f}%)" if vat == "incl" and rate else "")
        row = product_costs.set_cost(db, variant, str(ex), start, note[:1000], user.name or user.email)
        db.commit()
    except product_costs.CostError as exc:
        db.rollback()
        return JSONResponse({"error": str(exc)}, status_code=400)
    pnl.clear_cache()
    return JSONResponse({"ex": f"{Decimal(row.unit_cost_gbp):.2f}", "from": dates.fmt(row.effective_from), "notes": row.notes or ""})


def storage_months(db: Session, start: date, end: date) -> list[tuple[date, StorageCost | None]]:
    """The months of the period (24 at most, newest first) with the storage cost entered for each."""
    months, day = [], end.replace(day=1)
    while day >= start.replace(day=1) and len(months) < 24:
        months.append(day)
        day = (day - timedelta(days=1)).replace(day=1)
    saved = {s.month: s for s in db.scalars(select(StorageCost).where(StorageCost.month.in_(months)))} if months else {}
    return [(m, saved.get(m)) for m in months]


@router.post("/storage-costs", dependencies=PL)
async def save_storage_costs(request: Request, db: Session = Depends(get_db), user: User = Depends(require("storage_costs.edit"))):
    """Storage costs entered by hand, one GBP amount per month (blank or 0 removes it)."""
    form = await request.form()
    changed = 0
    for key, raw in form.items():
        if not key.startswith("storage_"):
            continue
        try:
            month = date.fromisoformat(key[len("storage_"):] + "-01")
        except ValueError:
            continue
        text = str(raw).strip().replace(",", "").replace("£", "")
        row = db.get(StorageCost, month)
        if not text or text in ("0", "0.00"):
            if row is not None:
                db.delete(row)
                changed += 1
            continue
        try:
            amount = Decimal(text).quantize(Decimal("0.01"))
        except InvalidOperation:
            flash(request, f"Storage cost for {month:%B %Y}: enter an amount in GBP, e.g. 250.00.", "error")
            db.rollback()
            return RedirectResponse(form.get("back") or "/reports/amazon/profit-loss", status_code=303)
        if amount < 0 or amount > 10_000_000:
            flash(request, f"Storage cost for {month:%B %Y}: must be zero or more.", "error")
            db.rollback()
            return RedirectResponse(form.get("back") or "/reports/amazon/profit-loss", status_code=303)
        if row is None:
            db.add(StorageCost(month=month, amount_gbp=amount, updated_by=user.name or user.email))
            changed += 1
        elif row.amount_gbp != amount:
            row.amount_gbp, row.updated_by = amount, user.name or user.email
            changed += 1
    db.commit()
    flash(request, f"Storage costs saved ({changed} month{'s' if changed != 1 else ''} changed)." if changed else "No changes.")
    back = str(form.get("back") or "")
    return RedirectResponse(back if back.startswith("/reports/") else "/reports/amazon/profit-loss", status_code=303)


@router.get("/amazon/profit-loss/sku/{key}", dependencies=PL)
def sku_detail(key: str, request: Request, db: Session = Depends(get_db)):
    filters, values, errors = read_filters(request)
    report = pnl.build(db, filters)
    if filters.skus:
        report = pnl.build(db, replace(filters, skus=()))
    row = next((r for r in report.rows if r.key == key), None)
    if row is None:
        raise HTTPException(status_code=404, detail="No P&L for that SKU in this period")
    single = pnl.build(db, replace(filters, skus=(key,)))
    return templates.TemplateResponse(request, "reports_pnl_sku.html", {
        "row": row, "report": single, "v": values, "query": query_string(values), "errors": errors,
        "currency_symbol": filters.symbol,
        "costs": single.costs_used.get(key, []), "tabs": AMAZON_TABS, "tab": "profit-loss",
        "chart": [[label, float(revenue), float(net)] for label, revenue, net in single.trend],
    })


def _money(value) -> str:
    return "" if value is None else f"{value:.2f}"


def export_rows(report: pnl.Report) -> list[list]:
    rows = []
    for r in report.rows + [report.total]:
        line = []
        for attr, _ in EXPORT_COLUMNS:
            value = getattr(r, attr)
            if attr == "cogs" and r.missing_cost:
                value = None
            line.append(value if attr in ("label", "name", "units") else (round(float(value), 2) if value is not None else None))
        rows.append(line)
    return rows


@router.get("/amazon/profit-loss/export.{kind}", dependencies=PL)
def export(kind: str, request: Request, db: Session = Depends(get_db)):
    if kind not in ("csv", "xlsx"):
        raise HTTPException(status_code=404)
    filters, values, _ = read_filters(request)
    report = pnl.build(db, filters)
    header = [label for _, label in EXPORT_COLUMNS]
    stem = f"Amazon P&L {filters.start.isoformat()} to {filters.end.isoformat()}"
    if kind == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([f"Amazon Profit & Loss, {dates.fmt(filters.start)} to {dates.fmt(filters.end)}, "
                         f"{pnl.ACCOUNTS[filters.marketplace]}, {filters.currency}, "
                         "excluding VAT (every figure; VAT is reclaimed or paid over)"])
        writer.writerow(header)
        for line in export_rows(report):
            writer.writerow(["" if v is None else v for v in line])
        return Response(out.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "P&L by SKU"
    sheet.append([f"Amazon Profit & Loss, {pnl.ACCOUNTS[filters.marketplace]}, {dates.fmt(filters.start)} to {dates.fmt(filters.end)} "
                  f"({filters.currency}), excluding VAT (every figure; VAT is reclaimed or paid over)"])
    sheet.append(header)
    for cell in sheet[2]:
        cell.font = Font(bold=True)
    for line in export_rows(report):
        sheet.append(line)
    for cell in sheet[sheet.max_row]:
        cell.font = Font(bold=True)
    fees = book.create_sheet("Fee breakdown")
    fees.append(["Category", f"Amount ({filters.currency})"])
    for _, label, amount in report.breakdown:
        fees.append([label, round(float(amount), 2)])
    out = io.BytesIO()
    book.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})


# ---------------------------------------------------------------- product costs


@router.get("/product-costs", dependencies=PL)
def costs_page(request: Request, q: str = "", db: Session = Depends(get_db)):
    variants = list(db.scalars(select(ProductVariant).where(ProductVariant.status != "archived").order_by(ProductVariant.master_sku)))
    if q:
        term = q.strip().casefold()
        variants = [v for v in variants if term in v.master_sku.casefold() or term in (v.name or "").casefold()]
    book = product_costs.CostBook.load(db)
    today = local_today()
    return templates.TemplateResponse(request, "product_costs.html", {
        "variants": variants, "book": book, "today": today, "q": q, "hints": product_costs.latest_po_prices(db),
        "current": {v.id: book.entry(v.id, today) for v in variants},
        "upcoming": {v.id: [c for c in book.history(v.id) if c.effective_from > today] for v in variants},
        "landed_in_pnl": bool(getattr(db.get(CompanyProfile, 1), "landed_costs_in_pnl", False)),
    })


@router.post("/product-costs", dependencies=PL)
def save_cost(request: Request, variant_id: int = Form(...), unit_cost: str = Form(""), effective_from: str = Form(""),
              notes: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require("product_costs.edit"))):
    variant = db.get(ProductVariant, variant_id)
    if variant is None:
        raise HTTPException(status_code=404)
    try:
        product_costs.set_cost(db, variant, unit_cost, effective_from, notes, user.name or user.email)
        db.commit()
        pnl.clear_cache()
    except product_costs.CostError as exc:
        db.rollback()
        flash(request, f"{variant.master_sku}: {exc}", "error")
    else:
        flash(request, f"{variant.master_sku}: cost saved.")
    return RedirectResponse(f"/reports/product-costs#cost-{variant.id}", status_code=303)


@router.post("/product-costs/bulk", dependencies=PL)
async def bulk_costs(request: Request, db: Session = Depends(get_db), user: User = Depends(require("product_costs.edit"))):
    """One effective date for every cost typed in the table (blank boxes are left alone)."""
    form = await request.form()
    effective = str(form.get("effective_from", ""))
    saved = 0
    try:
        for key, value in form.multi_items():
            if not key.startswith("cost-") or not str(value).strip():
                continue
            variant = db.get(ProductVariant, int(key[5:])) if key[5:].isdigit() else None
            if variant is None:
                continue
            try:
                product_costs.set_cost(db, variant, str(value), effective, str(form.get(f"notes-{variant.id}", "")),
                                       user.name or user.email)
            except product_costs.CostError as exc:
                raise product_costs.CostError(f"{variant.master_sku}: {exc}") from None
            saved += 1
        db.commit()
    except product_costs.CostError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was saved.", "error")
    else:
        flash(request, f"Saved {saved} cost{'s' if saved != 1 else ''}." if saved else "No costs were entered.")
    return RedirectResponse("/reports/product-costs", status_code=303)


@router.get("/product-costs/export.csv", dependencies=PL)
def export_costs(db: Session = Depends(get_db)):
    return Response(product_costs.export_csv(db), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="Product costs {date.today().isoformat()}.csv"'})


@router.post("/product-costs/import", dependencies=PL)
def import_costs(request: Request, document: UploadFile = File(...), db: Session = Depends(get_db),
                 user: User = Depends(require("product_costs.edit"))):
    try:
        saved = product_costs.import_csv(db, document.file.read(2 * 1024 * 1024 + 1), user.name or user.email)
        db.commit()
    except product_costs.CostError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was imported.", "error")
    else:
        flash(request, f"Imported {saved} cost{'s' if saved != 1 else ''}.")
    return RedirectResponse("/reports/product-costs", status_code=303)


# ---------------------------------------------------------------- eBay reports (services/ebay_reports.py)

EBAY_TABS = {"overview": "Overview", "monthly": "Monthly report", "settings": "Settings"}


def _ebay_back(form, fallback="/reports/ebay/monthly") -> str:
    back = str(form.get("back") or "")
    return back if back.startswith("/reports/ebay") else fallback


@router.get("/ebay")
def ebay_home(user: User = Depends(require("reports.ebay.view"))):
    return RedirectResponse("/reports/ebay/monthly", status_code=303)


@router.get("/ebay/overview")
def ebay_overview(request: Request, user: User = Depends(require("reports.ebay.view"))):
    return templates.TemplateResponse(request, "reports_ebay.html", {"tab": "overview", "tabs": EBAY_TABS})


@router.get("/ebay/monthly")
def ebay_monthly(request: Request, month: str = "", vat: str = "inc", sort: str = "", db: Session = Depends(get_db),
                 user: User = Depends(require("reports.ebay.view"))):
    from app.services import ebay_reports
    today = local_today()
    chosen = ebay_reports.parse_month(month, today)
    try:  # product costs typed on the page, carried over a postage change (not saved)
        typed = ebay_reports.read_choices(request.query_params)
        typed = ebay_reports.typed_to_ex(typed, "ex" if vat == "ex" else "inc", ebay_reports.vat_rates_for(db, "ex" if vat == "ex" else "inc"))
    except ebay_reports.ReportError:
        typed = {}
    sort = sort if sort in ebay_reports.SORTS else ebay_reports.DEFAULT_SORT
    report = ebay_reports.monthly(db, chosen, vat, costs=typed or None, sort=sort)
    settings = ebay_reports.Settings(db)
    return templates.TemplateResponse(request, "reports_ebay.html", {
        "sort": sort, "sorts": ebay_reports.SORTS, "column_sorts": ebay_reports.COLUMN_SORTS,
        "last_updated": ebay_reports.last_updated(db), "saved_reports": ebay_reports.saved_reports(db),
        "report_log": ebay_reports.report_log(db, chosen), "previous_month": ebay_reports.previous_month(chosen),
        "tab": "monthly", "tabs": EBAY_TABS, "report": report, "months": ebay_reports.month_options(today),
        "summary": ebay_reports.finance_summary(db, chosen, vat),
        "month": chosen, "vat": report.vat, "rates": report.rates, "today": today,
        "query": urlencode({"month": chosen.strftime("%Y-%m"), "vat": report.vat}), "fee_source": ebay_reports.fee_source,
        "sort_query": lambda key: urlencode({"month": chosen.strftime("%Y-%m"), "vat": report.vat, "sort": key}),
        "settings": settings, "month_end": ebay_reports.next_month(chosen) - timedelta(days=1),
        "price_overrides": ebay_reports.price_postage(db, chosen),
        "default_fee": settings.fee_percent(today),
    })


@router.get("/ebay/monthly/export.{kind}")
def ebay_monthly_export(kind: str, month: str = "", vat: str = "inc", db: Session = Depends(get_db),
                        user: User = Depends(require("reports.ebay.view"))):
    from app.services import ebay_reports
    if kind not in ("csv", "xlsx"):
        raise HTTPException(status_code=404)
    chosen = ebay_reports.parse_month(month, local_today())
    report = ebay_reports.monthly(db, chosen, vat)
    name = f"ebay-monthly-{chosen:%Y-%m}-{'incl' if report.vat == 'inc' else 'excl'}-vat"
    return _ebay_export(kind, ebay_reports.export_rows(report), ebay_reports.COLUMNS, name, chosen.strftime("%b %Y"))


def _ebay_export(kind: str, rows: list[dict], columns, name: str, title: str) -> Response:
    """The report's rows as CSV or Excel (product rows bold in Excel)."""
    headers = [label for _, label in columns]
    keys = [key for key, _ in columns]
    if kind == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if row.get(k) is None else row.get(k) for k in keys])
        return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    from openpyxl import Workbook
    from openpyxl.styles import Font
    book = Workbook()
    sheet = book.active
    sheet.title = title[:31]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)

    def number(value):
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, str):
            try:
                return float(Decimal(value)) if value.strip() and value.strip().lstrip("-").replace(".", "", 1).isdigit() else value
            except InvalidOperation:
                return value
        return value
    for row in rows:
        sheet.append([number(row.get(k)) if k not in ("sku", "name") else row.get(k) for k in keys])
        if not str(row.get("sku") or "").startswith("  "):
            for cell in sheet[sheet.max_row]:
                cell.font = Font(bold=True)
    out = io.BytesIO()
    book.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


@router.get("/ebay/settings")
def ebay_settings(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.view"))):
    from app.services import ebay_reports
    today = local_today()
    settings = ebay_reports.Settings(db)
    keys = sorted(settings.rates)
    latest = {key: max(settings.rates[key], key=lambda r: (r.effective_from, r.id)) for key in keys}
    return templates.TemplateResponse(request, "reports_ebay.html", {
        "tab": "settings", "tabs": EBAY_TABS, "today": today, "latest": latest, "history": ebay_reports.history(db),
        "fee": settings.fee_percent(today), "default_fee": ebay_reports.DEFAULT_FEE_PERCENT,
        "band_issues": ebay_reports.band_issues(settings.current_rates(today)),
    })


async def _ebay_change(request: Request, db: Session, change, done: str, fallback: str):
    from app.services import ebay_reports
    form = await request.form()
    try:
        change(form)
    except ebay_reports.ReportError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was saved.", "error")
        return RedirectResponse(_ebay_back(form, fallback), status_code=303)
    db.commit()
    flash(request, done)
    return RedirectResponse(_ebay_back(form, fallback), status_code=303)


@router.post("/ebay/settings/rates")
async def ebay_add_rate(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.settings"))):
    from app.services import ebay_reports
    return await _ebay_change(request, db, lambda form: ebay_reports.add_rate(db, dict(form), user),
                              "Postage rate added.", "/reports/ebay/settings")


@router.post("/ebay/settings/rates/{key}")
async def ebay_change_rate(key: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.settings"))):
    from app.services import ebay_reports
    return await _ebay_change(request, db, lambda form: ebay_reports.change_rate(db, key, dict(form), user),
                              "Postage rate changed: a new version from its date (the old one is kept).", "/reports/ebay/settings")


@router.post("/ebay/settings/rates/{key}/deactivate")
async def ebay_deactivate_rate(key: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.settings"))):
    from app.services import ebay_reports
    return await _ebay_change(request, db, lambda form: ebay_reports.deactivate_rate(db, key, form.get("effective_from"), user),
                              "Postage rate deactivated from its date (earlier months keep it).", "/reports/ebay/settings")


@router.post("/ebay/settings/fee")
async def ebay_fee(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.settings"))):
    from app.services import ebay_reports
    return await _ebay_change(request, db, lambda form: ebay_reports.set_fee_percent(db, form.get("fee_percent"), form.get("effective_from"), user),
                              "eBay fee % saved: a new version from its date.", "/reports/ebay/settings")


def _monthly_back(month: date, vat: str, anchor: str = "") -> str:
    return f"/reports/ebay/monthly?{urlencode({'month': month.strftime('%Y-%m'), 'vat': vat})}" + (f"#{anchor}" if anchor else "")


@router.post("/ebay/monthly/save")
async def ebay_save_report(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.save"))):
    """Save report: the month's report as it is now, frozen under a name (Saved reports)."""
    from app.services import ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    try:
        record = ebay_reports.save_report(db, month, vat, str(form.get("name") or ""), user)
    except ebay_reports.ReportError as exc:
        db.rollback()
        flash(request, f"{exc} The report wasn't saved.", "error")
        return RedirectResponse(_monthly_back(month, vat), status_code=303)
    db.commit()
    flash(request, f"Saved “{record.name}”: see Saved reports at the bottom.")
    return RedirectResponse(_monthly_back(month, vat, "saved-reports"), status_code=303)


@router.post("/ebay/monthly/cost")
async def ebay_choose_cost(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.costs"))):
    """One product's cost for this month only: one of its last five (entry) or a typed amount in the
    page's VAT mode. Logged. JSON for the page's script, else back to the report."""
    from fastapi.responses import JSONResponse
    from app.services import ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    product_id = str(form.get("product_id") or "")
    product = db.get(ProductVariant, int(product_id)) if product_id.isdigit() else None
    if product is None:
        raise HTTPException(404)
    wants_json = "application/json" in request.headers.get("accept", "")
    try:
        row = ebay_reports.choose_cost(db, product, month, vat, user, entry_key=str(form.get("entry") or ""), value=form.get("value"))
    except ebay_reports.ReportError as exc:
        db.rollback()
        if wants_json:
            return JSONResponse({"detail": f"{product.master_sku}: {exc}"}, status_code=400)
        flash(request, f"{product.master_sku}: {exc} Nothing was saved.", "error")
        return RedirectResponse(_monthly_back(month, vat, f"sku-{product.id}"), status_code=303)
    db.commit()
    shown = row.unit_cost_inc if vat == "inc" else row.unit_cost_ex
    if wants_json:
        return JSONResponse({"ok": True, "value": f"{shown:.2f}", "ex": f"{row.unit_cost_ex:.2f}", "inc": f"{row.unit_cost_inc:.2f}"})
    flash(request, f"{product.master_sku}: product cost £{shown:,.2f} for {month:%B %Y}.")
    return RedirectResponse(_monthly_back(month, vat, f"sku-{product.id}"), status_code=303)


@router.post("/ebay/monthly/costs")
async def ebay_save_costs(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.costs"))):
    """The cost boxes, all at once (without the page's script): each box changed from what it showed
    is this product's cost for the month (a chosen entry as it is, else typed in the VAT mode)."""
    from app.services import ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    shown = {r.product.id: r.cost_prefill for r in ebay_reports.monthly(db, month, vat).rows}
    saved = 0
    try:
        for product_id, before in shown.items():
            value, entry = str(form.get(f"cost-{product_id}") or "").strip(), str(form.get(f"entry-{product_id}") or "")
            if not value and not entry:
                continue
            if not entry and before is not None and ebay_reports._decimal(value, "product cost (£)") == before:
                continue  # unchanged
            ebay_reports.choose_cost(db, db.get(ProductVariant, product_id), month, vat, user, entry_key=entry, value=value)
            saved += 1
    except ebay_reports.ReportError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was saved.", "error")
        return RedirectResponse(_monthly_back(month, vat), status_code=303)
    db.commit()
    flash(request, f"{saved} product cost{'s' if saved != 1 else ''} saved for {month:%B %Y}." if saved else "No product costs changed.")
    return RedirectResponse(_monthly_back(month, vat), status_code=303)


@router.post("/ebay/monthly/copy-postage")
async def ebay_copy_postage(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.costs"))):
    """Use last month's postage: the month's postage choices replaced by last month's (per product
    and order size; automatic stays automatic). Logged."""
    from app.services import ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    copied = ebay_reports.copy_last_months_postage(db, month, user)
    db.commit()
    before = ebay_reports.previous_month(month)
    flash(request, f"Postage copied from {before:%B %Y}: {copied} choice{'s' if copied != 1 else ''} set by hand, the rest automatic.")
    return RedirectResponse(_monthly_back(month, vat), status_code=303)


def _saved(db: Session, record_id: int):
    from app.ebay_models import EbaySavedReport
    record = db.get(EbaySavedReport, record_id)
    if record is None or record.snapshot is None:
        raise HTTPException(status_code=404)
    return record


@router.get("/ebay/saved/{record_id}")
def ebay_saved_report(record_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require("reports.ebay.view"))):
    """A saved report, read-only: exactly as it was saved."""
    import json
    from app.services import ebay_reports
    record = _saved(db, record_id)
    return templates.TemplateResponse(request, "reports_ebay_saved.html", {"record": record, "snapshot": json.loads(record.snapshot),
                                                                          "table": ebay_reports.saved_table(record),
                                                                          "header": ebay_reports.saved_header(record),
                                                                          "tab": "monthly", "tabs": EBAY_TABS})


@router.get("/ebay/saved/{record_id}/export.{kind}")
def ebay_saved_export(record_id: int, kind: str, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.view"))):
    import json
    if kind not in ("csv", "xlsx"):
        raise HTTPException(status_code=404)
    record = _saved(db, record_id)
    snapshot = json.loads(record.snapshot)
    slug = "".join(c if c.isalnum() else "-" for c in (record.name or "report").lower()).strip("-")[:60] or "report"
    return _ebay_export(kind, snapshot["rows"], [tuple(c) for c in snapshot["columns"]],
                        f"ebay-saved-{record.month:%Y-%m}-{slug}", record.month.strftime("%b %Y"))


@router.post("/ebay/saved/{record_id}/delete")
def ebay_delete_saved(record_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require("reports.ebay.delete_saved"))):
    from app.services import ebay_reports
    record = _saved(db, record_id)
    month, name = record.month, record.name
    ebay_reports.delete_saved(db, record, user)
    db.commit()
    flash(request, f"Deleted the saved report “{name}”.")
    return RedirectResponse(_monthly_back(month, "inc", "saved-reports"), status_code=303)


def _back_to_monthly(form, month: date, vat: str, product_id: str) -> str:
    """The Monthly report after a postage change: the same month and VAT, the product costs typed
    on the page (not saved yet) carried over, and back at the product's row."""
    from app.services import ebay_reports
    try:
        typed = ebay_reports.read_choices(form)
    except ebay_reports.ReportError:
        typed = {}
    query = {"month": month.strftime("%Y-%m"), "vat": vat} | {f"cost-{k}": f"{v:.2f}" for k, v in sorted(typed.items())}
    return f"/reports/ebay/monthly?{urlencode(query)}" + (f"#sku-{product_id}" if product_id.isdigit() else "")


@router.post("/ebay/monthly/postage")
async def ebay_postage_override(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.costs"))):
    """Change a product's eBay postage from a date (a rate), or put it back to automatic (by weight)."""
    from app.services import ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    product_id = str(form.get("product_id") or "")
    back = _back_to_monthly(form, month, vat, product_id)
    product = db.get(ProductVariant, int(product_id)) if product_id.isdigit() else None
    if product is None:
        raise HTTPException(404)
    key = str(form.get("rate_key") or "")
    try:
        ebay_reports.set_product_postage(db, product, int(key) if key.isdigit() else None, form.get("effective_from"), user)
    except ebay_reports.ReportError as exc:
        db.rollback()
        flash(request, f"{product.master_sku}: {exc}", "error")
        return RedirectResponse(back, status_code=303)
    db.commit()
    flash(request, f"{product.master_sku}: postage " + ("changed." if key.isdigit() else "back to automatic (by weight)."))
    return RedirectResponse(back, status_code=303)


@router.post("/ebay/monthly/price-postage")
async def ebay_price_postage(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.costs"))):
    """Change the postage of one price row (a product's orders at one price, this month), or put it back to automatic."""
    from app.services import ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    product_id = str(form.get("product_id") or "")
    back = _back_to_monthly(form, month, vat, product_id)
    product = db.get(ProductVariant, int(product_id)) if product_id.isdigit() else None
    if product is None:
        raise HTTPException(404)
    key = str(form.get("rate_key") or "")
    try:
        ebay_reports.set_price_postage(db, product, month, form.get("price"), int(key) if key.isdigit() else None, user)
    except ebay_reports.ReportError as exc:
        db.rollback()
        flash(request, f"{product.master_sku}: {exc}", "error")
        return RedirectResponse(back, status_code=303)
    db.commit()
    flash(request, f"{product.master_sku} at £{form.get('price')}: postage " + ("changed for this month." if key.isdigit() else "back to automatic."))
    return RedirectResponse(back, status_code=303)


@router.post("/ebay/monthly/ads")
async def ebay_read_ads(request: Request, db: Session = Depends(get_db), user: User = Depends(require("reports.ebay.settings"))):
    """Read the month's Promoted Listings data from eBay (queued for the worker)."""
    from app.services import ebay_ads, ebay_reports
    form = await request.form()
    month = ebay_reports.parse_month(str(form.get("month") or ""), local_today())
    vat = "ex" if form.get("vat") == "ex" else "inc"
    for message in ebay_ads.request_month(db, month):
        flash(request, message)
    db.commit()
    return RedirectResponse(f"/reports/ebay/monthly?{urlencode({'month': month.strftime('%Y-%m'), 'vat': vat})}", status_code=303)


# Last: "/{channel}" would otherwise catch /reports/product-costs.
@router.get("/{channel}", dependencies=PL)
def channel_reports(channel: str, request: Request):
    if channel not in CHANNELS:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "reports_coming_soon.html", {"title": CHANNELS[channel], "channel": channel})


def _amazon_tab_page(tab: str):
    def page(request: Request, db: Session = Depends(get_db)):
        return amazon_tab(tab, request, db)
    page.__name__ = f"amazon_{tab.replace('-', '_')}"
    return page


# One route per Amazon report tab, each needing its own permission (Access Management → Roles & permissions).
for _tab, _permission in AMAZON_REPORT_PERMISSIONS.items():
    router.add_api_route(f"/amazon/{_tab}", _amazon_tab_page(_tab), methods=["GET"], dependencies=[Depends(require(_permission))])
assert set(AMAZON_REPORT_PERMISSIONS) == set(AMAZON_TABS)
