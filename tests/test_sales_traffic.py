"""Reports → Amazon reports → Sales & Traffic: Amazon's Sales and Traffic report read daily (day totals
and by child ASIN), the figures, what needs attention, the page and its permission."""
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import func, select

from app.amazon_listing_models import AmazonTraffic, AmazonTrafficDay
from app.models import MasterProduct, ProductVariant, Sku
from app.services import amazon, sales_traffic
from worker import jobs

TODAY = date(2026, 12, 14)
YESTERDAY = TODAY - timedelta(days=1)


def report(days=(), asins=()):
    return json.dumps({
        "salesAndTrafficByDate": [{"date": d.isoformat(), "salesByDate": {"unitsOrdered": units, "totalOrderItems": units,
                                   "orderedProductSales": {"amount": units * 10, "currencyCode": "GBP"}},
                                   "trafficByDate": {"sessions": sessions, "pageViews": sessions + 5, "buyBoxPercentage": 98.5}}
                                  for d, sessions, units in days],
        "salesAndTrafficByAsin": [{"parentAsin": "B0PARENT01", "childAsin": asin,
                                   "salesByAsin": {"unitsOrdered": units, "totalOrderItems": units,
                                                   "orderedProductSales": {"amount": units * 10, "currencyCode": "GBP"}},
                                   "trafficByAsin": {"sessions": sessions, "pageViews": sessions, "buyBoxPercentage": buy_box}}
                                  for asin, sessions, units, buy_box in asins]})


def test_reading_the_report():
    days, asins = sales_traffic.parse(report([(YESTERDAY, 100, 12)], [("b0oval0001", 60, 9, 100.0)]))
    assert days == [{"date": YESTERDAY, "sessions": 100, "page_views": 105, "buy_box_pct": D("98.50"), "units": 12,
                     "order_items": 12, "sales": D("120.00"), "currency": "GBP"}]
    assert asins[0]["asin"] == "B0OVAL0001" and asins[0]["parent_asin"] == "B0PARENT01" and asins[0]["sales"] == D("90.00")
    assert sales_traffic.parse("") == ([], [])


def test_the_sync_reads_the_totals_then_days_by_asin(db, monkeypatch):
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    asked = []

    def fetch(marketplace, kind, start, end, empty_if_cancelled=False, options=None):
        asked.append((start, end))
        assert kind == sales_traffic.REPORT and options == {"dateGranularity": "DAY", "asinGranularity": "CHILD"}
        if start != end:
            return report([(YESTERDAY - timedelta(days=i), 100, 10) for i in range(3)])
        return report([], [("B0OVAL0001", 40, 4, 100.0)])
    monkeypatch.setattr(amazon, "fetch_report", fetch)
    jobs._sync_sales_traffic()
    first = len(asked)
    assert asked[0] == (YESTERDAY - timedelta(days=sales_traffic.TOTAL_DAYS - 1), YESTERDAY)
    assert first == 1 + sales_traffic.REFRESH_DAYS + sales_traffic.ASIN_DAYS_PER_RUN  # some older days each run
    assert db.scalar(select(func.count()).select_from(AmazonTrafficDay)) >= 3
    assert db.scalar(select(func.count()).select_from(AmazonTraffic)) == first - 1
    asked.clear()
    jobs._sync_sales_traffic()  # the next run: the last days again, then older ones not read yet
    by_asin = [s for s, e in asked[1:]]
    assert by_asin[:2] == [YESTERDAY, YESTERDAY - timedelta(days=1)]
    assert YESTERDAY - timedelta(days=2) not in by_asin and len(by_asin) == first - 1


def test_when_amazons_report_quota_runs_out_the_run_keeps_what_it_saved(db, monkeypatch):
    from sp_api.base.exceptions import SellingApiRequestThrottledException
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    asked = []

    def fetch(marketplace, kind, start, end, empty_if_cancelled=False, options=None):
        asked.append(start)
        if len(asked) > 3:
            raise SellingApiRequestThrottledException([{"code": "QuotaExceeded"}])
        if start != end:
            return report([(YESTERDAY, 100, 10)])
        return report([], [("B0OVAL0001", 40, 4, 100.0)])
    monkeypatch.setattr(amazon, "fetch_report", fetch)
    assert jobs._sync_sales_traffic() == 1 + 2  # the totals and two days by ASIN: no failure
    assert len(asked) == 4  # stopped at the first refusal
    asked.clear()
    monkeypatch.setattr(amazon, "fetch_report", lambda *a, **k: (_ for _ in ()).throw(SellingApiRequestThrottledException([])))
    try:
        jobs._sync_sales_traffic()
        raise AssertionError("nothing saved: should fail")
    except RuntimeError as exc:
        assert "quota" in str(exc)


def add(db, day, sessions, units, asins=()):
    db.add(AmazonTrafficDay(marketplace="UK", date=day, sessions=sessions, page_views=sessions, units=units, order_items=units,
                            sales=D(units * 10), currency="GBP", buy_box_pct=D(99), asins_loaded=bool(asins), read_at=datetime.now(UTC)))
    for asin, s, u, bb in asins:
        db.add(AmazonTraffic(marketplace="UK", date=day, asin=asin, sessions=s, page_views=s, units=u, order_items=u,
                             sales=D(u * 10), buy_box_pct=D(bb)))


def shop(db):
    family = MasterProduct(name="Bread proofing baskets")
    db.add(family)
    db.flush()
    skus = []
    for code, asin in (("AMZ-OVAL", "B0OVAL0001"), ("AMZ-ROUND", "B0ROUND001")):
        variant = ProductVariant(master_sku=code, name=code, family_id=family.id)
        db.add(variant)
        db.flush()
        sku = Sku(seller_sku=code, asin=asin, title=code.title(), listing_status="active", master_variant_id=variant.id)
        db.add(sku)
        skus.append(sku)
    db.add(Sku(seller_sku="AMZ-LID", asin="B0LID00001", title="Lid", listing_status="active"))
    db.flush()
    # The 7 days before: plenty of visits and sales; the last 7: the oval loses the Buy Box, the lid stops converting.
    for back in range(14):
        day = YESTERDAY - timedelta(days=back)
        if back < 7:
            add(db, day, 50, 4, [("B0OVAL0001", 20, 1, 60), ("B0ROUND001", 10, 2, 100), ("B0LID00001", 20, 0, 100)])
        else:
            add(db, day, 40, 8, [("B0OVAL0001", 20, 4, 100), ("B0ROUND001", 10, 2, 100), ("B0LID00001", 10, 2, 100)])
    db.commit()


def test_the_figures_families_and_attention(db):
    shop(db)
    data = sales_traffic.page_data(db, "UK", 7)
    assert data["latest"] == YESTERDAY and data["asin_days"] == 7 and data["products"] == 3
    t, b = data["total"], data["total_before"]
    assert (t.sessions, t.units, t.conversion) == (350, 28, D("8.0")) and (b.sessions, b.conversion) == (280, D("20.0"))
    assert sales_traffic.change(t.sessions, b.sessions) == D("25.0") and sales_traffic.points(t.conversion, b.conversion) == D("-12.0")
    [baskets, lid] = data["families"]
    assert baskets.name == "Bread proofing baskets" and len(baskets.members) == 2 and baskets.now.sessions == 210
    assert baskets.now.buy_box == D("73.3")  # weighted by page views: (60×140 + 100×70) / 210
    kinds = {(kind, item.asin) for kind, item, _ in data["attention"]}
    assert ("buybox", "B0OVAL0001") in kinds and ("conversion", "B0LID00001") in kinds and ("rising", "B0LID00001") in kinds
    assert data["attention"][0][0] == "buybox"  # the worst first
    chart = sales_traffic.chart_svg(data["chart"])
    assert len(chart["bars"]) == 7 and chart["max_sessions"] == 50 and chart["line"]


def test_the_page_and_its_permission(logged_in, as_manager, db):
    page = logged_in.get("/reports/amazon/sales-traffic").text
    assert "data-traffic-empty" in page and "max-w-none" in page
    shop(db)
    page = logged_in.get("/reports/amazon/sales-traffic?days=7").text
    assert 'data-traffic-kpi="Sessions"' in page and "350" in page and "▲ 25.0%" in page and "▼ 12.0 pts" in page
    assert "Bread proofing baskets" in page and "2 variations" in page and page.count("hidden data-traffic-variation") == 2
    assert 'data-attention="buybox"' in page and "AMZ-OVAL" in page and "<svg" in page
    assert as_manager.get("/reports/amazon/sales-traffic").status_code == 403  # admins by default


def test_the_sync_is_on_the_schedule_and_has_a_button():
    from app.services import connected, manual_sync
    from worker import manual_jobs
    for job, label in (("sync_sales_traffic", "Amazon sales & traffic"), ("sync_listing_health", "Amazon listing health")):
        assert job in jobs.JOBS and job in manual_jobs._jobs() and job in connected.SELLER_JOBS
        assert manual_sync.JOBS[job] == label
