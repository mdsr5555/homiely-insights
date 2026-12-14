from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import DailySales, InventorySnapshot, Product, Sku, SyncRun
from app.services import amazon
from app.services.skus import listed_skus
from worker import jobs

UK_ID = "A1F83G8C2ARO7P"

LISTINGS = [
    {"seller_sku": "BPB-2P-O", "asin": "B0CHILD001", "title": "Grow Bags Orange", "status": "active"},
    {"seller_sku": "BPB-2P-R", "asin": "B0CHILD002", "title": "Grow Bags Red", "status": "inactive"},
    {"seller_sku": "BPB-PARENT", "asin": "B0PARENT01", "title": "Grow Bags", "status": "inactive"},
    {"seller_sku": "MAT-1", "asin": "B0LONE0001", "title": "Doormat", "status": "active"},
]


def _item(asin, title, parents=(), children=()):
    return {
        "asin": asin,
        "summaries": [{"marketplaceId": UK_ID, "itemName": title}],
        "relationships": [
            {
                "marketplaceId": UK_ID,
                "relationships": [{"parentAsins": list(parents), "childAsins": list(children)}],
            }
        ],
    }


CATALOG = {
    "B0CHILD001": _item("B0CHILD001", "Grow Bags Orange", parents=["B0PARENT01"]),
    "B0CHILD002": _item("B0CHILD002", "Grow Bags Red", parents=["B0PARENT01"]),
    "B0PARENT01": _item("B0PARENT01", "Homiely Grow Bags", children=["B0CHILD001", "B0CHILD002"]),
    "B0LONE0001": _item("B0LONE0001", "Homiely Doormat"),
}


def _fake_amazon(monkeypatch, calls):
    def fetch_listings_report(marketplace):
        calls.append(("listings", marketplace))
        return "report text"

    def fetch_catalog_items(asins, marketplace):
        calls.append(("catalog", marketplace, tuple(asins)))
        return [CATALOG[a] for a in asins if a in CATALOG]

    def iter_inventory_summaries(marketplace):
        calls.append(("inventory", marketplace))
        yield {
            "sellerSku": "BPB-2P-O - Fr",
            "asin": "B0CHILD001",
            "fnSku": "X00SHARED",
            "inventoryDetails": {"fulfillableQuantity": 12},
        }

    monkeypatch.setattr(amazon, "fetch_listings_report", fetch_listings_report)
    monkeypatch.setattr(amazon, "parse_listings", lambda text: [dict(r) for r in LISTINGS])
    monkeypatch.setattr(amazon, "fetch_catalog_items", fetch_catalog_items)
    monkeypatch.setattr(amazon, "iter_inventory_summaries", iter_inventory_summaries)
    # The real pruning SQL is Postgres-only; the tests run on SQLite.
    monkeypatch.setattr(jobs, "prune_snapshots", lambda session, now: 0)


def _sku(db, code):
    return db.scalar(select(Sku).where(Sku.seller_sku == code))


def test_sync_listings_creates_skus_parents_and_products(db, monkeypatch):
    calls = []
    _fake_amazon(monkeypatch, calls)

    assert jobs._sync_listings() == 4
    db.expire_all()

    # Every listing exists as a SKU, with status and title, even with no FBA stock.
    assert _sku(db, "BPB-2P-O").listing_status == "active"
    assert _sku(db, "BPB-2P-R").listing_status == "inactive"
    assert _sku(db, "MAT-1").title == "Doormat"

    # The parent is flagged (so it never appears); children know their parent.
    assert _sku(db, "BPB-PARENT").is_parent
    assert not _sku(db, "BPB-2P-O").is_parent
    assert _sku(db, "BPB-2P-O").parent_asin == "B0PARENT01"
    assert _sku(db, "MAT-1").parent_asin is None

    # No products are created any more.
    assert db.scalars(select(Product)).all() == []
    # Only the listed children appear in the app's SKU list.
    assert [s.seller_sku for s in listed_skus(db)] == ["BPB-2P-O", "MAT-1", "BPB-2P-R"]

    # Only the UK marketplace is used.
    assert {c[1] for c in calls} == {"UK"}


def test_sync_inventory_uk_only_and_new_skus_get_a_product(db, monkeypatch):
    calls = []
    _fake_amazon(monkeypatch, calls)
    jobs._sync_listings()
    calls.clear()

    assert jobs._sync_inventory() == 1
    db.expire_all()

    assert [c for c in calls if c[0] == "inventory"] == [("inventory", "UK")]
    snaps = db.scalars(select(InventorySnapshot)).all()
    assert [(s.marketplace, s.fulfillable) for s in snaps] == [("UK", 12)]

    # The "- Fr" SKU only came from FBA: it gets catalog details, but it isn't in the
    # UK listings report, so it isn't in the app's SKU list.
    fr = _sku(db, "BPB-2P-O - Fr")
    assert fr.parent_asin == "B0PARENT01" and fr.listing_status is None
    assert "BPB-2P-O - Fr" not in [s.seller_sku for s in listed_skus(db)]
    # Only the new, unchecked ASIN was looked up.
    assert ("catalog", "UK", ("B0CHILD001",)) in calls


def test_merge_listings_active_in_any_marketplace():
    uk = [{"seller_sku": "A", "asin": "B0A", "title": None, "status": "inactive"}]
    fr = [{"seller_sku": "A", "asin": None, "title": "Titre", "status": "active"}]
    assert jobs.merge_listings([uk, fr]) == [
        {"seller_sku": "A", "asin": "B0A", "title": "Titre", "listing_status": "active", "fulfillment_channel": None}
    ]


def test_merge_listings_fba_wins():
    uk = [{"seller_sku": "A", "asin": "B0A", "title": "T", "status": "active", "fulfillment_channel": "FBM"}]
    fr = [{"seller_sku": "A", "asin": "B0A", "title": "T", "status": "active", "fulfillment_channel": "FBA"}]
    assert jobs.merge_listings([uk, fr])[0]["fulfillment_channel"] == "FBA"
    assert jobs.merge_listings([fr, uk])[0]["fulfillment_channel"] == "FBA"
    assert jobs.merge_listings([uk])[0]["fulfillment_channel"] == "FBM"


# ---------------------------------------------------------------- sales


def test_sync_sales_replaces_the_last_three_days(db, monkeypatch):
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    calls = []

    def fetch_report(marketplace, report_type, start=None, end=None, empty_if_cancelled=False):
        calls.append((marketplace, report_type, start, empty_if_cancelled))
        return "orders report text"

    sales = [
        amazon.DailySale("BPB-2P-O", "B0CHILD001", date(2026, 10, 3), units=2,
                         order_ids={"a", "b"}, revenue=Decimal("19.98"), currency="GBP"),
        amazon.DailySale("NEW-SKU", "B0NEW00001", date(2026, 10, 4), units=1, order_ids={"c"}),
    ]
    monkeypatch.setattr(amazon, "fetch_report", fetch_report)
    monkeypatch.setattr(amazon, "parse_orders", lambda text, marketplace, tz: sales)

    # A sales sync already succeeded today, so this one re-reads only 3 days.
    db.add(SyncRun(job="sync_sales", started_at=datetime(2026, 10, 5, 0, 0, tzinfo=UTC), status="success"))
    sku = Sku(seller_sku="BPB-2P-O")
    db.add(sku)
    db.flush()
    db.add_all(
        [
            # Inside the 3 days: replaced (e.g. the order was cancelled since).
            DailySales(sku_id=sku.id, marketplace="UK", date=date(2026, 10, 2), units=5,
                       orders=5, revenue=0, currency="GBP"),
            # Older: kept.
            DailySales(sku_id=sku.id, marketplace="UK", date=date(2026, 10, 1), units=7,
                       orders=7, revenue=0, currency="GBP"),
        ]
    )
    db.commit()

    assert jobs._sync_sales() == 2
    db.expire_all()

    (marketplace, report_type, start, empty_if_cancelled), = calls
    assert (marketplace, report_type, empty_if_cancelled) == ("UK", amazon.ORDERS_REPORT, True)
    assert start.date() == date(2026, 10, 2)

    by_day = {(db.get(Sku, r.sku_id).seller_sku, r.date): r for r in db.scalars(select(DailySales))}
    assert set(by_day) == {
        ("BPB-2P-O", date(2026, 10, 1)),
        ("BPB-2P-O", date(2026, 10, 3)),
        ("NEW-SKU", date(2026, 10, 4)),
    }
    assert (by_day[("BPB-2P-O", date(2026, 10, 3))].units, by_day[("BPB-2P-O", date(2026, 10, 3))].orders) == (2, 2)
    assert by_day[("NEW-SKU", date(2026, 10, 4))].currency == "GBP"  # filled in when blank


def test_the_first_sales_sync_of_the_day_rereads_29_days(db, monkeypatch):
    """So an order cancelled more than 3 days after it was placed drops out too (as on Seller
    Central's Sales dashboard); the later syncs that day re-read 3 days."""
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    ranges = []
    monkeypatch.setattr(jobs, "_sync_sales_range", lambda m, a, b: ranges.append((a, b)) or 1)
    # Yesterday's sync and today's failed one don't count.
    db.add_all([SyncRun(job="sync_sales", started_at=datetime(2026, 10, 4, 21, 0, tzinfo=UTC), status="success"),
                SyncRun(job="sync_sales", started_at=datetime(2026, 10, 5, 3, 0, tzinfo=UTC), status="failed")])
    db.commit()
    jobs._sync_sales()
    assert ranges == [(today - timedelta(days=29), today + timedelta(days=1))]
    assert (ranges[0][1] - ranges[0][0]).days <= 30  # within the orders report's limit
    db.add(SyncRun(job="sync_sales", started_at=datetime(2026, 10, 5, 6, 0, tzinfo=UTC), status="success"))
    db.commit()
    ranges.clear()
    jobs._sync_sales()
    assert ranges == [(today - timedelta(days=3), today + timedelta(days=1))]


def test_backfill_goes_back_newest_first_in_30_day_chunks_with_pauses(db, monkeypatch):
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    ranges, sleeps = [], []
    monkeypatch.setattr(jobs, "_sync_sales_range", lambda m, a, b: ranges.append((m, a, b)) or 1)

    assert jobs._backfill_sales(1, sleep=sleeps.append) == len(ranges)
    assert ranges[0][2] == today + timedelta(days=1)  # newest month first
    assert ranges[-1][1] == today - timedelta(days=365)
    assert all(b - a <= timedelta(days=30) for _, a, b in ranges)
    assert all(ranges[i][1] == ranges[i + 1][2] for i in range(len(ranges) - 1))  # no gaps
    assert {m for m, _, _ in ranges} == {"UK"}
    assert len(ranges) == 13
    assert sleeps == [60] * 12  # a pause between chunks, not before the first


def test_backfill_defaults_to_five_years_at_most(db, monkeypatch):
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    ranges = []
    monkeypatch.setattr(jobs, "_sync_sales_range", lambda m, a, b: ranges.append((a, b)) or 1)
    jobs._backfill_sales(sleep=lambda s: None)
    assert ranges[-1][0] == today - timedelta(days=365 * 5)
    ranges.clear()
    jobs._backfill_sales(9, sleep=lambda s: None)  # capped at 5
    assert ranges[-1][0] == today - timedelta(days=365 * 5)


def test_backfill_stops_when_amazon_refuses_older_dates(db, monkeypatch):
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    calls = []

    def sync(m, a, b):
        calls.append(a)
        if len(calls) == 4:
            raise RuntimeError("Report ended with status FATAL")
        return 1

    monkeypatch.setattr(jobs, "_sync_sales_range", sync)
    assert jobs._backfill_sales(5, sleep=lambda s: None) == 3
    assert len(calls) == 4  # stopped, didn't carry on into older months


def test_backfill_still_raises_other_errors(db, monkeypatch):
    monkeypatch.setattr(jobs, "_local_today", lambda: date(2026, 10, 5))

    def sync(m, a, b):
        raise ConnectionError("network down")

    monkeypatch.setattr(jobs, "_sync_sales_range", sync)
    with pytest.raises(ConnectionError):
        jobs._backfill_sales(1, sleep=lambda s: None)


def test_backfill_stops_after_six_empty_months(db, monkeypatch, capsys):
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    calls = []

    def sync(m, a, b):
        calls.append(a)
        return 5 if len(calls) <= 3 else 0  # three months of orders, then nothing

    monkeypatch.setattr(jobs, "_sync_sales_range", sync)
    assert jobs._backfill_sales(5, sleep=lambda s: None) == 15
    assert len(calls) == 3 + 6
    assert "Sales history now starts on" in capsys.readouterr().out


def test_amazon_refuses_dates():
    assert jobs._amazon_refuses_dates(RuntimeError("Report ended with status FATAL"))
    assert jobs._amazon_refuses_dates(ValueError("Invalid dataStartTime"))
    assert not jobs._amazon_refuses_dates(ConnectionError("timeout"))


def test_day_chunks():
    d = date(2026, 1, 1)
    assert jobs.day_chunks(d, d + timedelta(days=65)) == [
        (d, d + timedelta(days=30)),
        (d + timedelta(days=30), d + timedelta(days=60)),
        (d + timedelta(days=60), d + timedelta(days=65)),
    ]
    assert jobs.day_chunks(d, d) == []


def test_catalog_refresh_stores_main_image(db, monkeypatch):
    db.add(Sku(seller_sku="BPB-2P-O", asin="B0CHILD001", listing_status="active"))
    db.commit()
    item = _item("B0CHILD001", "Grow Bags Orange", parents=["B0PARENT01"])
    item["images"] = [{"marketplaceId": UK_ID, "images": [
        {"variant": "MAIN", "link": "https://m.media-amazon.com/images/I/x._SL500_.jpg", "width": 500}
    ]}]
    monkeypatch.setattr(amazon, "fetch_catalog_items", lambda asins, m: [item])

    jobs.refresh_catalog(only_unchecked=False)
    db.expire_all()
    assert _sku(db, "BPB-2P-O").image_url == "https://m.media-amazon.com/images/I/x._SL500_.jpg"


def test_catalog_refresh_stores_barcode(db, monkeypatch):
    db.add(Sku(seller_sku="BPB-2P-O", asin="B0CHILD001", listing_status="active"))
    db.commit()
    item = _item("B0CHILD001", "Grow Bags Orange")
    item["identifiers"] = [{"marketplaceId": UK_ID, "identifiers": [
        {"identifierType": "UPC", "identifier": "012345678905"},
        {"identifierType": "GTIN", "identifier": "00012345678905"},
    ]}]
    calls = []
    monkeypatch.setattr(amazon, "fetch_catalog_items", lambda asins, m: calls.append(asins) or [item])

    jobs.refresh_catalog(only_unchecked=False)
    db.expire_all()
    sku = _sku(db, "BPB-2P-O")
    assert (sku.gtin_type, sku.gtin) == ("GTIN", "00012345678905")


def test_sales_sync_only_replaces_amazon_rows(db, monkeypatch):
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    monkeypatch.setattr(amazon, "fetch_report", lambda *a, **k: "orders report text")
    monkeypatch.setattr(amazon, "parse_orders", lambda text, marketplace, tz: [])

    sku = Sku(seller_sku="BPB-2P-O")
    db.add(sku)
    db.flush()
    for channel in ("amazon", "ebay"):
        db.add(DailySales(sku_id=sku.id, channel=channel, marketplace="UK", date=date(2026, 10, 3),
                          units=4, orders=4, revenue=0, currency="GBP"))
    db.commit()

    jobs._sync_sales()  # Amazon now reports no sales for those days
    db.expire_all()
    left = [(r.channel, r.units) for r in db.scalars(select(DailySales))]
    assert left == [("ebay", 4)]


def test_catalog_refresh_clears_a_stale_picture(db, monkeypatch):
    db.add(Sku(seller_sku="BPB-4P-OO", asin="B0CHILD001", listing_status="active",
               image_url="https://m.media-amazon.com/images/I/some-other-product.jpg"))
    db.commit()
    monkeypatch.setattr(amazon, "fetch_catalog_items", lambda asins, m: [_item("B0CHILD001", "No images")])
    jobs.refresh_catalog(only_unchecked=False)
    db.expire_all()
    assert _sku(db, "BPB-4P-OO").image_url is None  # placeholder, not someone else's picture


def test_only_the_listings_report_can_change_an_asin(db, monkeypatch):
    calls = []
    _fake_amazon(monkeypatch, calls)
    jobs._sync_listings()  # BPB-2P-O is listed on B0CHILD001
    monkeypatch.setattr(amazon, "iter_inventory_summaries", lambda m: iter([
        {"sellerSku": "BPB-2P-O", "asin": "B0SOMEOTHER", "fnSku": "X00X", "inventoryDetails": {}},
        {"sellerSku": "NEW-SKU", "asin": "B0NEW00001", "fnSku": "X00Y", "inventoryDetails": {}},
    ]))
    jobs._sync_inventory()
    db.expire_all()
    assert _sku(db, "BPB-2P-O").asin == "B0CHILD001"  # inventory can't move it to another ASIN
    assert _sku(db, "NEW-SKU").asin == "B0NEW00001"  # but fills it in when missing


def test_the_one_off_sync_says_each_step_and_amazon_reports_say_they_are_still_waiting(monkeypatch, caplog):
    """`python -m worker.main --once` can wait minutes for Amazon: it logs each step (and how
    long it took), and a report being prepared says "still waiting" about every minute."""
    import logging
    from types import SimpleNamespace

    from app.services import amazon
    from worker import main

    for _, job in main.ONCE_STEPS:
        monkeypatch.setattr(main.jobs, job, lambda job=job: job != "sync_sales")
    caplog.set_level(logging.INFO)
    assert main.run_once() is False
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0] == "Step 1 of 4: listings…" and "Step 2 of 4: stock done (0 s)" in lines
    assert "Step 3 of 4: sales FAILED (see above) (0 s)" in lines and lines[-1] == "One-off sync finished: some steps failed"

    statuses = iter(["IN_QUEUE"] * 4 + ["IN_PROGRESS"] * 4 + ["CANCELLED"])

    class FakeReports:
        def __init__(self, **kwargs):
            pass

        def create_report(self, **params):
            return SimpleNamespace(payload={"reportId": "R1"})

        def get_report(self, report_id):
            return SimpleNamespace(payload={"processingStatus": next(statuses)})

    monkeypatch.setattr(amazon, "Reports", FakeReports)
    monkeypatch.setattr(amazon, "_credentials", lambda: {})
    caplog.clear()
    assert amazon.fetch_report("UK", "GET_X", empty_if_cancelled=True, sleep=lambda s: None) == ""
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0] == "Amazon UK: GET_X requested, waiting for Amazon to prepare it…"
    waiting = [line for line in lines if "still waiting" in line]
    assert waiting and all("GET_X" in line and "it gives up after 30" in line for line in waiting)
    assert len(waiting) == 8 * amazon.REPORT_POLL_SECONDS // 60  # about one a minute
