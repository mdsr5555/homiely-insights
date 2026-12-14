"""Reports → Amazon → Search & Brand: how shoppers find (or don't find) Homiely's products on
Amazon search, and what to do about it.

Sources:
- Brand Analytics' **Search Query Performance** report (by week and ASIN): for each search query
  that led shoppers to the ASIN, the whole market's searches, impressions, clicks, basket adds and
  purchases, and the ASIN's own. Homiely's share of each step is the KPI that matters: impression
  share (are we seen), click share (are we chosen), basket-add and purchase share (do we win).
- Brand Analytics' **Search Catalog Performance** report (by week and ASIN): each ASIN's search
  funnel, all queries together.
- Amazon Ads' **search term** report (amazon_ads.REPORTS["ST"], by day): what shoppers typed that
  showed the Sponsored Products ads, with spend and orders.
Amazon gives no organic rank position through its APIs; impression and click share are how
visible Homiely is on each query.

Both Brand Analytics reports need the Brand Analytics role (Brand Registry). They're asked for one
week at a time (Sunday to Saturday), the query report for at most ASIN_CHARS characters of ASINs
at a time, so the worker reads at most WEEKS_PER_RUN missing weeks per account a run (newest
first) and the last WEEKS_BACK weeks fill in over a few days.
"""
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.amazon_search_models import AmazonAdsSearchTerm, AmazonSearchCatalog, AmazonSearchLoad, AmazonSearchQuery
from app.models import DailySales, Sku, SyncRun

QUERIES_REPORT = "GET_BRAND_ANALYTICS_SEARCH_QUERY_PERFORMANCE_REPORT"
CATALOG_REPORT = "GET_BRAND_ANALYTICS_SEARCH_CATALOG_PERFORMANCE_REPORT"
JOB = "sync_search_brand"
WEEKS_BACK = 13
WEEKS_PER_RUN = 4
READY_AFTER_DAYS = 3  # Amazon has a week's figures a few days after its Saturday
RETRY_EMPTY_DAYS = 14  # a recent week that came back empty is asked again (Amazon may not have it yet)
ASIN_CHARS = 200  # the query report's limit on its ASIN list
ASIN_SALES_DAYS = 90  # the ASINs asked about: those sold in the last 90 days
PERIODS = {1: "Last week", 4: "Last 4 weeks", 13: "Last 13 weeks"}
# Thresholds for the lists (also in the page's ⓘ).
LOW_IMPRESSION_SHARE = Decimal("10")  # % : an opportunity below this
LEAK_RATIO = Decimal("0.6")  # a step's share under 60% of the step before: a leak
STRONG_PURCHASE_SHARE = Decimal("20")  # %
LIST_SIZE = 25
TABLE_ROWS = 200  # Top search queries: the most searched shown (thousands of rows froze the page); search finds the rest

# ---------------------------------------------------------------- weeks (pure)


def week_start(day: date) -> date:
    """The Sunday starting `day`'s week (Amazon's weeks run Sunday to Saturday)."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def ready_weeks(today: date, back: int = WEEKS_BACK) -> list[date]:
    """The last `back` complete weeks Amazon should have figures for, newest first."""
    last = week_start(today - timedelta(days=READY_AFTER_DAYS)) - timedelta(days=7)
    return [last - timedelta(days=7 * i) for i in range(back)]


def asin_batches(asins: list[str], limit: int = ASIN_CHARS) -> list[str]:
    """ASINs in space-separated lists of at most `limit` characters."""
    batches, current = [], ""
    for asin in sorted(set(a for a in asins if a)):
        joined = f"{current} {asin}" if current else asin
        if len(joined) > limit and current:
            batches.append(current)
            current = asin
        else:
            current = joined
    if current:
        batches.append(current)
    return batches


# ---------------------------------------------------------------- reading the reports (pure)


def _money(value) -> tuple[Decimal | None, str | None]:
    if not isinstance(value, dict) or value.get("amount") is None:
        return None, None
    return Decimal(str(value["amount"])).quantize(Decimal("0.01")), value.get("currencyCode")


def _records(text: str) -> list[dict]:
    if not text or not text.strip():
        return []
    return json.loads(text).get("dataByAsin") or []


def parse_queries(text: str) -> list[dict]:
    rows = []
    for r in _records(text):
        q, imp, clk, cart, buy = (r.get(k) or {} for k in ("searchQueryData", "impressionData", "clickData", "cartAddData",
                                                             "purchaseData"))
        query = (q.get("searchQuery") or "").strip().lower()
        if not query or not r.get("asin"):
            continue
        total_price, currency = _money(clk.get("totalMedianClickPrice"))
        asin_price, asin_currency = _money(clk.get("asinMedianClickPrice"))
        rows.append({
            "start_date": date.fromisoformat(r["startDate"][:10]), "end_date": date.fromisoformat(r["endDate"][:10]),
            "asin": r["asin"], "search_query": query, "query_rank": q.get("searchQueryScore"),
            "query_volume": int(q.get("searchQueryVolume") or 0),
            "total_impressions": int(imp.get("totalQueryImpressionCount") or 0), "asin_impressions": int(imp.get("asinImpressionCount") or 0),
            "total_clicks": int(clk.get("totalClickCount") or 0), "asin_clicks": int(clk.get("asinClickCount") or 0),
            "total_cart_adds": int(cart.get("totalCartAddCount") or 0), "asin_cart_adds": int(cart.get("asinCartAddCount") or 0),
            "total_purchases": int(buy.get("totalPurchaseCount") or 0), "asin_purchases": int(buy.get("asinPurchaseCount") or 0),
            "total_click_price": total_price, "asin_click_price": asin_price, "currency": currency or asin_currency,
        })
    return rows


def parse_catalog(text: str) -> list[dict]:
    rows = []
    for r in _records(text):
        if not r.get("asin"):
            continue
        imp, clk, cart, buy = (r.get(k) or {} for k in ("impressionData", "clickData", "cartAddData", "purchaseData"))
        sales, currency = _money(buy.get("searchTrafficSales"))
        rows.append({
            "start_date": date.fromisoformat(r["startDate"][:10]), "end_date": date.fromisoformat(r["endDate"][:10]),
            "asin": r["asin"], "impressions": int(imp.get("impressionCount") or 0), "clicks": int(clk.get("clickCount") or 0),
            "cart_adds": int(cart.get("cartAddCount") or 0), "purchases": int(buy.get("purchaseCount") or 0),
            "sales": sales or Decimal(0), "currency": currency,
        })
    return rows


# ---------------------------------------------------------------- what to load, and storing (the worker)


def brand_asins(db: Session, marketplace: str, today: date) -> list[str]:
    """The ASINs asked about: every (child) ASIN sold in the marketplace in the last ASIN_SALES_DAYS."""
    found = db.scalars(select(Sku.asin).distinct().join(DailySales, DailySales.sku_id == Sku.id).where(
        DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.units > 0,
        DailySales.date >= today - timedelta(days=ASIN_SALES_DAYS), Sku.is_parent.is_(False), Sku.asin.is_not(None)))
    return sorted(a for a in found if a)


def weeks_to_load(db: Session, marketplace: str, today: date) -> list[tuple[date, list[str]]]:
    """At most WEEKS_PER_RUN weeks still to read, newest first, each with the reports it needs
    ("catalog", "queries")."""
    loaded = defaultdict(set)
    for report, start in db.execute(select(AmazonSearchLoad.report, AmazonSearchLoad.start_date)
                                    .where(AmazonSearchLoad.marketplace == marketplace)):
        loaded[start].add(report)
    out = []
    for start in ready_weeks(today):
        missing = [r for r in ("catalog", "queries") if r not in loaded[start]]
        if missing:
            out.append((start, missing))
        if len(out) >= WEEKS_PER_RUN:
            break
    return out


def store_week(db: Session, marketplace: str, report: str, start: date, rows: list[dict], now: datetime, today: date) -> int:
    """One week of one report, in place of what was there. Remembered as read, unless it came back
    empty while still recent (Amazon may not have it yet: asked again next time)."""
    model = AmazonSearchQuery if report == "queries" else AmazonSearchCatalog
    db.execute(delete(model).where(model.marketplace == marketplace, model.start_date == start))
    if report == "queries":  # one row per ASIN and query (Amazon shouldn't repeat one; just in case)
        rows = list({(r["asin"], r["search_query"]): r for r in rows}.values())
    else:
        rows = list({r["asin"]: r for r in rows}.values())
    db.add_all(model(marketplace=marketplace, **{**r, "start_date": start}) for r in rows)
    if rows or (today - start).days > RETRY_EMPTY_DAYS:
        db.execute(delete(AmazonSearchLoad).where(AmazonSearchLoad.marketplace == marketplace, AmazonSearchLoad.report == report,
                                                  AmazonSearchLoad.start_date == start))
        db.add(AmazonSearchLoad(marketplace=marketplace, report=report, start_date=start, loaded_at=now, rows=len(rows)))
    db.flush()
    return len(rows)


def refused_message(exc: Exception) -> str | None:
    """Amazon refusing Brand Analytics in plain words (the app's role), else None."""
    text = f"{type(exc).__name__} {exc}"
    if "403" in text or "Forbidden" in text or "Unauthorized" in text or "AccessDenied" in text:
        return ("Amazon refused Brand Analytics: the Seller Central connection needs renewing with the Brand Analytics role "
                "(Solution Provider Portal → the app → Roles).")
    return None


# ---------------------------------------------------------------- the page


def _share(ours: int, total: int) -> Decimal | None:
    return (Decimal(ours) / total * 100).quantize(Decimal("0.1")) if total else None


def _rate(part: int, whole: int) -> Decimal | None:
    return (Decimal(part) / whole * 100).quantize(Decimal("0.01")) if whole else None


@dataclass
class Query:
    query: str
    volume: int = 0
    total_impressions: int = 0
    impressions: int = 0
    total_clicks: int = 0
    clicks: int = 0
    total_cart_adds: int = 0
    cart_adds: int = 0
    total_purchases: int = 0
    purchases: int = 0
    market_prices: list = field(default_factory=list)
    our_prices: list = field(default_factory=list)
    asins: set = field(default_factory=set)
    ad_cost: Decimal = Decimal(0)
    ad_orders: int = 0
    previous: "Query | None" = None

    @property
    def impression_share(self):
        return _share(self.impressions, self.total_impressions)

    @property
    def click_share(self):
        return _share(self.clicks, self.total_clicks)

    @property
    def cart_share(self):
        return _share(self.cart_adds, self.total_cart_adds)

    @property
    def purchase_share(self):
        return _share(self.purchases, self.total_purchases)

    @property
    def our_ctr(self):
        return _rate(self.clicks, self.impressions)

    @property
    def market_ctr(self):
        return _rate(self.total_clicks, self.total_impressions)

    @property
    def our_conversion(self):
        return _rate(self.purchases, self.clicks)

    @property
    def market_conversion(self):
        return _rate(self.total_purchases, self.total_clicks)

    @property
    def market_price(self):
        return (sum(self.market_prices) / len(self.market_prices)).quantize(Decimal("0.01")) if self.market_prices else None

    @property
    def our_price(self):
        return (sum(self.our_prices) / len(self.our_prices)).quantize(Decimal("0.01")) if self.our_prices else None

    def change(self, name: str):
        """Points of change in a share against the previous period."""
        now, before = getattr(self, name), getattr(self.previous, name) if self.previous else None
        return None if now is None or before is None else now - before


def _queries(db: Session, marketplace: str, weeks: list[date], asin: str | None) -> dict[str, Query]:
    """Each query over the weeks: the market's figures once a week (the same on every ASIN's row),
    Homiely's summed over its ASINs (or the one ASIN chosen)."""
    if not weeks:
        return {}
    statement = select(AmazonSearchQuery).where(AmazonSearchQuery.marketplace == marketplace, AmazonSearchQuery.start_date.in_(weeks))
    market: dict[tuple, AmazonSearchQuery] = {}
    found: dict[str, Query] = {}
    for r in db.scalars(statement):
        q = found.setdefault(r.search_query, Query(r.search_query))
        key = (r.search_query, r.start_date)
        if key not in market:
            market[key] = r
            q.volume += r.query_volume
            q.total_impressions += r.total_impressions
            q.total_clicks += r.total_clicks
            q.total_cart_adds += r.total_cart_adds
            q.total_purchases += r.total_purchases
            if r.total_click_price is not None:
                q.market_prices.append(r.total_click_price)
        if asin and r.asin != asin:
            continue
        q.asins.add(r.asin)
        q.impressions += r.asin_impressions
        q.clicks += r.asin_clicks
        q.cart_adds += r.asin_cart_adds
        q.purchases += r.asin_purchases
        if r.asin_click_price is not None and r.asin_clicks:
            q.our_prices.append(r.asin_click_price)
    if asin:
        found = {k: q for k, q in found.items() if asin in q.asins}
    return found


def _totals(queries) -> dict:
    t = Query("all")
    for q in queries:
        for name in ("volume", "total_impressions", "impressions", "total_clicks", "clicks", "total_cart_adds", "cart_adds",
                     "total_purchases", "purchases"):
            setattr(t, name, getattr(t, name) + getattr(q, name))
    return {"volume": t.volume, "impression_share": t.impression_share, "click_share": t.click_share, "cart_share": t.cart_share,
            "purchase_share": t.purchase_share, "our_ctr": t.our_ctr, "market_ctr": t.market_ctr,
            "our_conversion": t.our_conversion, "market_conversion": t.market_conversion,
            "with_sales": sum(1 for q in queries if q.purchases), "queries": len(queries), "purchases": t.purchases}


@dataclass
class AdTerm:
    term: str
    impressions: int = 0
    clicks: int = 0
    cost: Decimal = Decimal(0)
    sales: Decimal = Decimal(0)
    orders: int = 0
    exact: bool = False  # targeted as an exact-match keyword already
    keywords: set = field(default_factory=set)

    @property
    def acos(self):
        return (self.cost / self.sales * 100).quantize(Decimal("0.1")) if self.sales else None


def ad_terms(db: Session, marketplace: str, start: date, end: date) -> dict[str, AdTerm] | None:
    """The Sponsored Products search terms of the account's Amazon Ads profile, start..end; None
    when Amazon Ads isn't connected or has no profile for it."""
    from app.services import amazon_ads
    profile = amazon_ads.profile_for(db, marketplace) if amazon_ads.connected(db) else None
    if profile is None:
        return None
    found: dict[str, AdTerm] = {}
    for r in db.scalars(select(AmazonAdsSearchTerm).where(AmazonAdsSearchTerm.profile_id == profile.id,
                                                          AmazonAdsSearchTerm.date >= start, AmazonAdsSearchTerm.date <= end)):
        t = found.setdefault(r.search_term, AdTerm(r.search_term))
        t.impressions += r.impressions
        t.clicks += r.clicks
        t.cost += Decimal(r.cost)
        t.sales += Decimal(r.sales)
        t.orders += r.orders
        if r.keyword:
            t.keywords.add(r.keyword)
        if r.match_type == "EXACT" and r.keyword.strip().lower() == r.search_term:
            t.exact = True
    return found


def loaded_weeks(db: Session, marketplace: str) -> list[date]:
    weeks = set(db.scalars(select(AmazonSearchQuery.start_date).distinct().where(AmazonSearchQuery.marketplace == marketplace)))
    weeks |= set(db.scalars(select(AmazonSearchCatalog.start_date).distinct().where(AmazonSearchCatalog.marketplace == marketplace)))
    return sorted(weeks, reverse=True)


def synced(db: Session) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.job == JOB).order_by(SyncRun.id.desc()).limit(1))


def page_data(db: Session, marketplace: str, weeks: int = 4, asin: str | None = None, find: str = "") -> dict:
    available = loaded_weeks(db, marketplace)
    run = synced(db)
    if not available:
        return {"weeks": [], "run": run}
    current, previous = available[:weeks], available[weeks:2 * weeks]
    queries = _queries(db, marketplace, current, asin)
    before = _queries(db, marketplace, previous, asin) if len(previous) == len(current) else {}
    for q in queries.values():
        q.previous = before.get(q.query)
    start, end = min(current), max(current) + timedelta(days=6)
    terms = ad_terms(db, marketplace, start, end)
    if terms:
        for q in queries.values():
            t = terms.get(q.query)
            if t is not None:
                q.ad_cost, q.ad_orders = t.cost, t.orders
    by_volume = sorted(queries.values(), key=lambda q: (-q.volume, q.query))
    kpis, kpis_before = _totals(queries.values()), (_totals(before.values()) if before else None)

    def lead(q, a, b):  # b's share under LEAK_RATIO of a's
        x, y = getattr(q, a), getattr(q, b)
        return x is not None and y is not None and x > 0 and y < x * LEAK_RATIO

    opportunities = [q for q in by_volume if (q.impression_share or 0) < LOW_IMPRESSION_SHARE and q.total_purchases][:LIST_SIZE]
    unclicked = [q for q in by_volume if q.impressions >= 50 and lead(q, "impression_share", "click_share")][:LIST_SIZE]
    unbought = [q for q in by_volume if q.clicks >= 10 and lead(q, "click_share", "purchase_share")][:LIST_SIZE]
    strongholds = [q for q in by_volume if (q.purchase_share or 0) >= STRONG_PURCHASE_SHARE and q.purchases >= 3][:LIST_SIZE]
    ads = None
    if terms == {}:  # connected, but no search terms loaded for these weeks (yet): not "£0 wasted"
        ads = {"empty": True}
    elif terms is not None:
        wasted = sorted((t for t in terms.values() if t.cost > 0 and not t.orders), key=lambda t: (-t.cost, t.term))
        winners = sorted((t for t in terms.values() if t.orders >= 2 and not t.exact), key=lambda t: (-t.orders, t.cost, t.term))
        ads = {"wasted": wasted[:LIST_SIZE], "wasted_cost": sum((t.cost for t in wasted), Decimal(0)), "wasted_count": len(wasted),
               "winners": winners[:LIST_SIZE], "cost": sum((t.cost for t in terms.values()), Decimal(0)), "terms": len(terms)}

    # Each ASIN's search funnel (all queries), the same weeks.
    catalog: dict[str, dict] = {}
    for r in db.scalars(select(AmazonSearchCatalog).where(AmazonSearchCatalog.marketplace == marketplace,
                                                          AmazonSearchCatalog.start_date.in_(current))):
        c = catalog.setdefault(r.asin, {"asin": r.asin, "impressions": 0, "clicks": 0, "cart_adds": 0, "purchases": 0,
                                        "sales": Decimal(0)})
        for name in ("impressions", "clicks", "cart_adds", "purchases"):
            c[name] += getattr(r, name)
        c["sales"] += Decimal(r.sales)
    titles = {}
    for s in db.scalars(select(Sku).where(Sku.asin.in_(list(catalog) + ([asin] if asin else [])), Sku.is_parent.is_(False))):
        titles.setdefault(s.asin, (s.seller_sku, s.title or "", s.display_image, s.id))
    for c in catalog.values():
        c["ctr"], c["conversion"] = _rate(c["clicks"], c["impressions"]), _rate(c["purchases"], c["clicks"])
        c["sku"], c["title"], c["image"], c["sku_id"] = titles.get(c["asin"], (None, "", None, None))
    funnel = {name: sum(c[name] for c in catalog.values()) for name in ("impressions", "clicks", "cart_adds", "purchases")}
    funnel["sales"] = sum((c["sales"] for c in catalog.values()), Decimal(0))
    find = find.strip().lower()
    matching = [q for q in by_volume if find in q.query.lower()] if find else by_volume
    asin_choices = sorted(((a, titles.get(a, (a, "", None, None))) for a in catalog), key=lambda x: x[1][0] or x[0])
    return {"weeks": current, "available": available, "start": start, "end": end, "run": run, "queries": matching[:TABLE_ROWS], "query_matches": len(matching), "query_total": len(by_volume),
            "kpis": kpis, "kpis_before": kpis_before, "opportunities": opportunities, "unclicked": unclicked, "unbought": unbought,
            "strongholds": strongholds, "ads": ads, "catalog": sorted(catalog.values(), key=lambda c: -c["impressions"]),
            "funnel": funnel, "asin_choices": asin_choices,
            "currency": next((q.currency for q in db.scalars(select(AmazonSearchQuery).where(
                AmazonSearchQuery.marketplace == marketplace, AmazonSearchQuery.currency.is_not(None)).limit(1))), None)}
