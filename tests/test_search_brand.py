"""Reports → Amazon → Search & Brand: Brand Analytics' search reports (read a week at a time), the
Amazon Ads search terms, the figures, the lists and the page."""
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import func, select

from app.amazon_ads_models import AmazonAdsProfile
from app.amazon_search_models import AmazonAdsSearchTerm, AmazonSearchCatalog, AmazonSearchLoad, AmazonSearchQuery
from app.models import DailySales, SyncRun
from app.services import amazon, amazon_ads, search_brand
from worker import jobs

from .test_reports import shop  # noqa: F401  (a fixture)

TODAY = date(2026, 12, 10)  # a Thursday
WEEK = date(2026, 11, 29)  # the last week Amazon has: Sunday 29 Nov to Saturday 5 Dec


def money(amount, code="GBP"):
    return {"amount": amount, "currencyCode": code}


def query(asin, text, volume, imp, our_imp, clicks, our_clicks, carts, our_carts, buys, our_buys, start=WEEK):
    return {"startDate": start.isoformat(), "endDate": (start + timedelta(days=6)).isoformat(), "asin": asin,
            "searchQueryData": {"searchQuery": text, "searchQueryScore": 1, "searchQueryVolume": volume},
            "impressionData": {"totalQueryImpressionCount": imp, "asinImpressionCount": our_imp, "asinImpressionShare": 0},
            "clickData": {"totalClickCount": clicks, "totalClickRate": 0, "asinClickCount": our_clicks, "asinClickShare": 0,
                          "totalMedianClickPrice": money(14.99), "asinMedianClickPrice": money(12.99),
                          "totalSameDayShippingClickCount": 0, "totalOneDayShippingClickCount": 0, "totalTwoDayShippingClickCount": 0},
            "cartAddData": {"totalCartAddCount": carts, "asinCartAddCount": our_carts},
            "purchaseData": {"totalPurchaseCount": buys, "asinPurchaseCount": our_buys}}


def report(*rows):
    return json.dumps({"reportSpecification": {"reportType": search_brand.QUERIES_REPORT}, "dataByAsin": list(rows)})


QUERIES = report(
    # "oval basket": both ovals show; the market's figures are the same on each ASIN's row.
    query("B0OVAL0001", "Oval Basket", 5000, 20000, 3000, 2000, 400, 600, 150, 300, 90),
    query("B0OVAL0002", "oval basket", 5000, 20000, 1000, 2000, 100, 600, 30, 300, 10),
    # "storage basket": big, and you're hardly seen: an opportunity.
    query("B0OVAL0001", "storage basket", 9000, 50000, 500, 5000, 40, 1500, 10, 700, 3),
    # "round basket": seen a lot, clicked little.
    query("B0ROUND001", "round basket", 2000, 8000, 2000, 900, 50, 200, 10, 100, 4),
    # "wicker basket": clicked, not bought.
    query("B0ROUND001", "wicker basket", 1500, 6000, 600, 600, 120, 150, 10, 80, 2),
)
CATALOG = json.dumps({"dataByAsin": [
    {"startDate": WEEK.isoformat(), "endDate": "2026-12-05", "asin": "B0OVAL0001",
     "impressionData": {"impressionCount": 40000}, "clickData": {"clickCount": 900}, "cartAddData": {"cartAddCount": 200},
     "purchaseData": {"purchaseCount": 110, "searchTrafficSales": money(1650.5), "conversionRate": 0.12}}]})


def test_weeks_and_asin_lists():
    assert search_brand.week_start(TODAY) == date(2026, 12, 6) and search_brand.week_start(date(2026, 12, 6)) == date(2026, 12, 6)
    weeks = search_brand.ready_weeks(TODAY)
    assert weeks[0] == WEEK and weeks[1] == WEEK - timedelta(days=7) and len(weeks) == 13
    assert all(w.weekday() == 6 for w in weeks)  # Sundays
    # Monday 7 Dec: the week that ended on Saturday isn't ready yet.
    assert search_brand.ready_weeks(date(2026, 12, 7))[0] == date(2026, 11, 22)
    asins = [f"B0{i:08d}" for i in range(40)]
    batches = search_brand.asin_batches(asins)
    assert all(len(b) <= 200 for b in batches) and sorted(" ".join(batches).split()) == sorted(asins) and len(batches) == 3


def test_reading_the_reports():
    rows = search_brand.parse_queries(QUERIES)
    first = rows[0]
    assert first["search_query"] == "oval basket" and first["start_date"] == WEEK and first["query_volume"] == 5000
    assert first["asin_purchases"] == 90 and first["total_click_price"] == D("14.99") and first["currency"] == "GBP"
    [catalog] = search_brand.parse_catalog(CATALOG)
    assert catalog["impressions"] == 40000 and catalog["sales"] == D("1650.50") and catalog["purchases"] == 110
    assert search_brand.parse_queries("") == [] and search_brand.parse_catalog(" ") == []


def sold(db, shop):
    db.add_all(DailySales(sku_id=shop[k].id, channel="amazon", marketplace="UK", date=TODAY - timedelta(days=5), units=1, orders=1,
                          revenue=D("12"), currency="GBP") for k in ("a", "c"))
    db.commit()


def fake(monkeypatch, texts):
    asked = []

    def fetch(marketplace, report_type, start=None, end=None, empty_if_cancelled=False, sleep=None, options=None):
        asked.append((marketplace, report_type, start, end, dict(options or {})))
        return texts.get((report_type, start), "")

    monkeypatch.setattr(amazon, "fetch_report", fetch)
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    return asked


def test_the_sync_reads_a_few_weeks_a_run_and_remembers_them(db, shop, monkeypatch):  # noqa: F811
    sold(db, shop)
    asked = fake(monkeypatch, {(search_brand.QUERIES_REPORT, WEEK): QUERIES, (search_brand.CATALOG_REPORT, WEEK): CATALOG,
                               (search_brand.CATALOG_REPORT, WEEK - timedelta(days=70)): CATALOG.replace(WEEK.isoformat(), "2026-09-20")})
    jobs._sync_search_brand()
    weeks = sorted({a[2] for a in asked}, reverse=True)
    assert weeks == search_brand.ready_weeks(TODAY)[:search_brand.WEEKS_PER_RUN]  # newest first, 4 a run
    q = next(a for a in asked if a[1] == search_brand.QUERIES_REPORT)
    assert q[4] == {"reportPeriod": "WEEK", "asin": "B0OVAL0001 B0ROUND001"} and q[3] == q[2] + timedelta(days=6)
    assert next(a for a in asked if a[1] == search_brand.CATALOG_REPORT)[4] == {"reportPeriod": "WEEK"}
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(AmazonSearchQuery)) == 5
    assert db.scalar(select(func.count()).select_from(AmazonSearchCatalog)) == 1
    # Remembered as read: the week with figures, and empty weeks more than RETRY_EMPTY_DAYS old
    # (a recent empty week is asked again: Amazon may not have it yet).
    loads = {(r.report, r.start_date): r.rows for r in db.scalars(select(AmazonSearchLoad))}
    assert loads[("queries", WEEK)] == 5 and loads[("catalog", WEEK)] == 1 and loads[("catalog", WEEK - timedelta(days=7))] == 0
    asked.clear()
    jobs._sync_search_brand()
    assert WEEK not in {a[2] for a in asked} and min(a[2] for a in asked) == WEEK - timedelta(days=49)  # the next 4 weeks
    for _ in range(3):
        jobs._sync_search_brand()
    assert db.scalar(select(func.count()).select_from(AmazonSearchLoad).where(AmazonSearchLoad.report == "catalog")) == 13
    asked.clear()
    jobs._sync_search_brand()
    assert asked == []  # all 13 weeks read: nothing more to ask


def test_refused_brand_analytics_says_what_to_do(db, shop, monkeypatch):  # noqa: F811
    sold(db, shop)

    def fetch(*args, **kwargs):
        raise RuntimeError("SellingApiForbiddenException: 403 Access to requested resource is denied")

    monkeypatch.setattr(amazon, "fetch_report", fetch)
    assert not jobs.sync_search_brand()
    run = db.scalar(select(SyncRun).where(SyncRun.job == "sync_search_brand"))
    assert run.status == "failed" and "Brand Analytics role" in run.error


def load(db, monkeypatch):
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    for kind, rows in (("queries", search_brand.parse_queries(QUERIES)), ("catalog", search_brand.parse_catalog(CATALOG))):
        search_brand.store_week(db, "UK", kind, WEEK, rows, datetime.now(UTC), TODAY)
    # The week before: "oval basket" at a lower share.
    before = report(query("B0OVAL0001", "oval basket", 4000, 16000, 1600, 1600, 200, 500, 60, 250, 40, start=WEEK - timedelta(days=7)))
    search_brand.store_week(db, "UK", "queries", WEEK - timedelta(days=7), search_brand.parse_queries(before), datetime.now(UTC), TODAY)
    db.commit()


def ads(db, monkeypatch):
    profile = AmazonAdsProfile(profile_id=111, country_code="UK", currency="GBP", marketplace="UK", selected=True)
    db.add(profile)
    db.flush()
    day = WEEK + timedelta(days=2)
    db.add_all([
        AmazonAdsSearchTerm(profile_id=profile.id, date=day, search_term="cheap laundry bin", keyword="basket", match_type="BROAD",
                            clicks=30, cost=D("21.40"), sales=D("0"), orders=0, currency="GBP"),
        AmazonAdsSearchTerm(profile_id=profile.id, date=day, search_term="oval basket", keyword="oval basket", match_type="EXACT",
                            clicks=50, cost=D("30.00"), sales=D("150"), orders=6, currency="GBP"),
        AmazonAdsSearchTerm(profile_id=profile.id, date=day, search_term="large storage basket", keyword="storage basket",
                            match_type="PHRASE", clicks=20, cost=D("9.00"), sales=D("60"), orders=3, currency="GBP"),
        AmazonAdsSearchTerm(profile_id=profile.id, date=WEEK - timedelta(days=30), search_term="old term", clicks=5,
                            cost=D("5"), currency="GBP"),  # outside the weeks
    ])
    db.commit()
    monkeypatch.setattr(amazon_ads, "connected", lambda db: True)


def test_the_figures_and_lists(db, shop, monkeypatch):  # noqa: F811
    load(db, monkeypatch)
    ads(db, monkeypatch)
    data = search_brand.page_data(db, "UK", weeks=1)
    assert data["weeks"] == [WEEK] and data["start"] == WEEK and data["end"] == WEEK + timedelta(days=6)
    q = {x.query: x for x in data["queries"]}
    oval = q["oval basket"]
    # The market counted once (not once per ASIN), Homiely's two ASINs added together.
    assert oval.volume == 5000 and oval.total_impressions == 20000 and oval.impressions == 4000
    assert oval.impression_share == D("20.0") and oval.click_share == D("25.0") and oval.purchase_share == D("33.3")
    assert oval.change("impression_share") == D("10.0")  # 10% the week before
    assert oval.ad_cost == D("30.00") and oval.ad_orders == 6
    assert [x.query for x in data["queries"]][0] == "storage basket"  # most searched first
    assert [x.query for x in data["opportunities"]] == ["storage basket"]
    assert [x.query for x in data["unclicked"]] == ["round basket"]  # 25% seen, 5.6% clicked
    # 20% of clicks but 2.5% of purchases; "storage basket" too (0.8% of clicks, 0.4% of purchases).
    assert [x.query for x in data["unbought"]] == ["storage basket", "wicker basket"]
    assert [x.query for x in data["strongholds"]] == ["oval basket"]
    k = data["kpis"]
    assert k["volume"] == 5000 + 9000 + 2000 + 1500 and k["with_sales"] == 4 and k["purchases"] == 109
    assert data["kpis_before"] is not None and data["kpis_before"]["purchases"] == 40
    a = data["ads"]
    assert [t.term for t in a["wasted"]] == ["cheap laundry bin"] and a["wasted_cost"] == D("21.40")
    assert [t.term for t in a["winners"]] == ["large storage basket"]  # "oval basket" is already an exact keyword
    assert a["cost"] == D("60.40")
    [c] = data["catalog"]
    assert c["sku"] == "AMZ-OVAL" and c["ctr"] == D("2.25") and c["conversion"] == D("12.22")
    # One product only: its own figures against the same market.
    one = search_brand.page_data(db, "UK", weeks=1, asin="B0ROUND001")
    assert {x.query for x in one["queries"]} == {"round basket", "wicker basket"}


def test_the_page(logged_in, db, shop, monkeypatch):  # noqa: F811
    page = logged_in.get("/reports/amazon/search-brand").text
    assert "max-w-none" in page and "data-search-empty" in page
    load(db, monkeypatch)
    page = logged_in.get("/reports/amazon/search-brand?weeks=1").text
    assert "data-search-empty" not in page and 'data-search-kpi="Purchase share"' in page
    assert 'data-search-list="opportunities"' in page and "storage basket" in page and "data-search-no-ads" in page
    assert "Search funnel by product" in page and "AMZ-OVAL" in page
    ads(db, monkeypatch)
    page = logged_in.get("/reports/amazon/search-brand?weeks=1").text
    assert 'data-search-ads-list="wasted"' in page and "cheap laundry bin" in page
    assert "▲ 10.0 pts" in page  # "oval basket": 20% of impressions, 10% the week before
    assert "▲ 5.0 pts" in logged_in.get("/reports/amazon/search-brand?weeks=1&asin=B0OVAL0001").text  # that ASIN alone: 15% from 10%


def test_the_ads_search_term_report_is_stored_apart(db):
    profile = AmazonAdsProfile(profile_id=111, country_code="UK", currency="GBP", marketplace="UK", selected=True)
    db.add(profile)
    db.flush()
    rows = amazon_ads.search_term_rows([
        {"date": "2026-12-01", "searchTerm": "Oval Basket ", "keyword": "oval basket", "matchType": "exact", "campaignName": "C",
         "impressions": 100, "clicks": 5, "cost": 2.5, "sales7d": 30, "purchases7d": 2, "unitsSoldClicks7d": 2},
        {"date": "2026-12-01", "searchTerm": "oval basket", "keyword": "oval basket", "matchType": "EXACT", "campaignName": "C",
         "impressions": 10, "clicks": 1, "cost": 0.5, "sales7d": 0, "purchases7d": 0, "unitsSoldClicks7d": 0},
        {"date": "2026-12-01", "searchTerm": "b0x123", "targeting": "asin=\"B0X123\"", "impressions": 4, "clicks": 1, "cost": 0.4}], "GBP")
    assert len(rows) == 2
    oval = next(r for r in rows if r["search_term"] == "oval basket")
    assert oval["clicks"] == 6 and oval["cost"] == D("3.00") and oval["match_type"] == "EXACT"
    assert amazon_ads.store(db, profile, "ST", date(2026, 12, 1), date(2026, 12, 1), rows) == 2
    assert db.scalar(select(func.count()).select_from(AmazonAdsSearchTerm)) == 2
    assert "ST" not in amazon_ads.SPEND_KINDS  # never counted as more ad spend


def test_the_sync_is_on_the_schedule_and_has_a_button():
    from app.services import connected, manual_sync
    from worker import manual_jobs
    assert "sync_search_brand" in jobs.JOBS and "sync_search_brand" in manual_jobs._jobs()
    assert manual_sync.JOBS["sync_search_brand"] == "Amazon search (Brand Analytics)" and "sync_search_brand" in connected.SELLER_JOBS


def test_the_top_queries_table_shows_the_most_searched_and_search_finds_the_rest(logged_in, db, shop, monkeypatch):  # noqa: F811
    """Thousands of rows froze the page: it shows TABLE_ROWS, and the search box looks through them all."""
    load(db, monkeypatch)
    monkeypatch.setattr(search_brand, "TABLE_ROWS", 2)
    data = search_brand.page_data(db, "UK", weeks=1)
    assert [q.query for q in data["queries"]] == ["storage basket", "oval basket"]
    assert (data["query_matches"], data["query_total"]) == (4, 4)
    assert len(data["opportunities"]) == 1  # the lists still look at every query
    found = search_brand.page_data(db, "UK", weeks=1, find="Wicker")
    assert [q.query for q in found["queries"]] == ["wicker basket"] and found["query_matches"] == 1
    page = logged_in.get("/reports/amazon/search-brand?weeks=1").text
    assert "the 2 most searched of 4" in page
    page = logged_in.get("/reports/amazon/search-brand?weeks=1&q=wicker").text
    assert "1 matching “wicker”" in page and 'value="wicker"' in page
    assert page.count("data-search-row") == 1


def test_ads_connected_but_no_search_terms_loaded_yet_isnt_shown_as_zero(logged_in, db, shop, monkeypatch):  # noqa: F811
    load(db, monkeypatch)
    db.add(AmazonAdsProfile(profile_id=111, country_code="UK", currency="GBP", marketplace="UK", selected=True))
    db.commit()
    monkeypatch.setattr(amazon_ads, "connected", lambda db: True)
    assert search_brand.page_data(db, "UK", weeks=1)["ads"] == {"empty": True}
    page = logged_in.get("/reports/amazon/search-brand?weeks=1").text
    assert "data-search-ads-empty" in page and "data-search-ads-list" not in page and "£0.00" not in page
