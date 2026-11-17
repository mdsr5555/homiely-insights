"""Returns: reading Amazon's two returns reports, return rates, the sync and the pages."""
from datetime import date, timedelta

from sqlalchemy import func, select

from app.models import AmazonReturn, DailySales
from app.services import amazon, returns
from app.services.sales import local_today
from worker import jobs

from .test_web import seed

TZ = "Europe/London"

FBA_REPORT = (
    "return-date\torder-id\tsku\tasin\tfnsku\tproduct-name\tquantity\tfulfillment-center-id\t"
    "detailed-disposition\treason\tstatus\tlicense-plate-number\tcustomer-comments\n"
    "2026-09-30T23:30:00+00:00\t203-1234567-1234567\tBPB-2P-O\tB0FPGGGX47\tX001\tBasket\t2\tLTN1\t"
    "CUSTOMER_DAMAGED\tDEFECTIVE\tUnit returned to inventory\tLPN123\tLid was cracked\n"
    "2026-09-29T10:00:00+00:00\t203-7654321-7654321\tOTHER-SKU\tB0FPGGGX47\tX002\tBasket\t1\tLTN1\t"
    "SELLABLE\tCR-UNWANTED_ITEM\tReimbursed\tLPN124\t\n"
)
FBM_REPORT = (
    "Order ID\tOrder date\tReturn request date\tReturn request status\tAmazon RMA ID\tBuyer name\t"
    "ASIN\tMerchant SKU\tItem Name\tReturn quantity\tReturn reason\tTracking ID\n"
    "205-1112223-3334445\t20-Sep-2026\t28-Sep-2026\tApproved\tDxyz\tJane Doe\tB0OTHER001\tFBM-1\t"
    "Mat\t1\tBought by mistake\t1Z999\n"
)


def test_fba_report_keeps_what_was_returned_and_no_buyer_details():
    rows = returns.parse_fba_returns(FBA_REPORT, TZ)
    assert len(rows) == 2
    first = rows[0]
    # 23:30 UTC on 30 September is already 1 October in the UK (BST).
    assert (first.return_date, first.seller_sku, first.asin, first.quantity) == (date(2026, 10, 1), "BPB-2P-O", "B0FPGGGX47", 2)
    assert (first.reason, first.disposition, first.status, first.comment) == (
        "DEFECTIVE", "CUSTOMER_DAMAGED", "Unit returned to inventory", "Lid was cracked")
    assert rows[1].comment is None
    # The order ID, fulfilment centre and licence plate are kept (the Returns tab shows them);
    # the product name and FNSKU aren't needed and no buyer details exist in this report.
    assert (first.order_id, first.fulfillment_center, first.license_plate) == ("203-1234567-1234567", "LTN1", "LPN123")


def test_fbm_report_by_return_date():
    [row] = returns.parse_fbm_returns(FBM_REPORT, TZ)
    assert (row.channel, row.return_date, row.seller_sku, row.asin, row.quantity) == ("fbm", date(2026, 9, 28), "FBM-1", "B0OTHER001", 1)
    assert (row.reason, row.status, row.disposition) == ("Bought by mistake", "Approved", None)
    assert "Jane Doe" not in str(vars(row)) and "1Z999" not in str(vars(row))  # no buyer, no tracking
    assert row.order_id == "205-1112223-3334445"
    # Comma-separated works too, and rows without a date or SKU are skipped.
    csv_text = "Return request date,Merchant SKU,Return quantity\n2026-09-27,FBM-2,3\n,FBM-3,1\n"
    assert [(r.seller_sku, r.quantity) for r in returns.parse_fbm_returns(csv_text, TZ)] == [("FBM-2", 3)]
    assert returns.parse_fbm_returns("", TZ) == []


def test_dates_reasons_and_conditions_in_plain_english():
    assert returns.parse_when("2026-09-30", TZ) == date(2026, 9, 30)
    assert returns.parse_when("30/09/2026", TZ) == date(2026, 9, 30)
    assert returns.parse_when("2026-01-10 23:30:00 UTC", TZ) == date(2026, 1, 10)  # GMT in winter
    assert returns.parse_when("soon", TZ) is None
    assert returns.reason_label("CR-UNWANTED_ITEM") == "No longer needed"
    assert returns.reason_label("DEFECTIVE") == "Defective / doesn't work"
    assert returns.reason_label("SOME_NEW_CODE") == "Some new code"
    assert returns.reason_label("Bought by mistake") == "Bought by mistake"
    assert returns.reason_label(None) == "No reason given"
    assert returns.disposition_label("CUSTOMER_DAMAGED") == "Damaged by customer"
    assert returns.disposition_label(None) == "Not reported (FBM)"


def test_return_rate():
    assert returns.rate(3, 120) == 2.5
    assert returns.rate(0, 50) == 0.0
    assert returns.rate(4, 0) is None


def add_sales(db, sku, marketplace, units, day):
    db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace=marketplace, date=day, units=units, orders=units,
                      revenue=0, currency="GBP"))


def add_return(db, sku, marketplace, quantity, day, reason="DEFECTIVE", disposition="DEFECTIVE", comment=None):
    db.add(AmazonReturn(marketplace=marketplace, channel="fba", return_date=day, sku_id=sku.id if sku else None,
                        seller_sku=sku.seller_sku if sku else "UNKNOWN-1", asin=None, quantity=quantity,
                        reason=reason, disposition=disposition, comment=comment))


def test_summary_top_skus_and_breakdowns(db):
    orange, orange_fr, *_ = seed(db)
    today = local_today()
    add_sales(db, orange, "UK", 100, today - timedelta(days=2))
    add_sales(db, orange, "UK", 100, today - timedelta(days=40))
    add_return(db, orange, "UK", 3, today - timedelta(days=1))
    add_return(db, orange, "UK", 1, today - timedelta(days=1), reason="CR-UNWANTED_ITEM", disposition="SELLABLE")
    add_return(db, orange, "UK", 2, today - timedelta(days=45))
    add_return(db, orange_fr, "FR", 1, today - timedelta(days=3))  # no FR sales synced
    db.commit()

    cards = returns.summary(db, today, ("UK", "FR"))
    uk = {c["days"]: c for c in cards["UK"]}
    assert (uk[7]["returned"], uk[7]["sold"], uk[7]["rate"]) == (4, 100, 4.0)
    assert (uk[90]["returned"], uk[90]["sold"], uk[90]["rate"]) == (6, 200, 3.0)
    assert {c["days"]: (c["returned"], c["rate"]) for c in cards["FR"]}[30] == (1, None)

    [top] = returns.top_skus(db, today, 30, ("UK",))
    assert (top["seller_sku"], top["returned"], top["rate"], top["reason"]) == ("BPB-2P-O", 4, 4.0, "Defective / doesn't work")
    data = returns.page_data(db, today, ("UK", "FR"), market="ALL", days=30)
    assert [(b["label"], b["units"]) for b in data["reasons"]] == [("Defective / doesn't work", 4), ("No longer needed", 1)]
    assert [(b["label"], b["share"]) for b in data["dispositions"]] == [("Defective", 80), ("Sellable", 20)]
    # Filters: marketplace, reason, SKU text, period.
    assert sum(r.quantity for r in returns.page_data(db, today, ("UK", "FR"), market="FR")["rows"]) == 1
    assert len(returns.page_data(db, today, ("UK", "FR"), market="ALL", reason="No longer needed")["rows"]) == 1
    assert returns.page_data(db, today, ("UK", "FR"), market="ALL", sku_text="nothing-like-it")["rows"] == []
    assert len(returns.page_data(db, today, ("UK", "FR"), market="ALL", days=90)["rows"]) == 4


def fake_reports(monkeypatch, texts):
    """amazon.fetch_report replaced: returns texts[report type] (or raises it if an exception)."""
    asked = []

    def fetch(marketplace, report_type, start=None, end=None, empty_if_cancelled=False, sleep=None):
        asked.append((marketplace, report_type, start, end))
        value = texts.get(report_type, "")
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(amazon, "fetch_report", fetch)
    return asked


def test_sync_stores_returns_matches_skus_and_replaces_the_period(db, monkeypatch):
    orange, *_ = seed(db)
    texts = {returns.FBA_RETURNS_REPORT: FBA_REPORT, returns.FBM_RETURNS_REPORT: FBM_REPORT}
    asked = fake_reports(monkeypatch, texts)
    first, end = date(2026, 9, 1), date(2026, 10, 2)
    assert sum(jobs._sync_returns_range(first, end).values()) == 3  # each return once, UK's and FR's reports alike
    assert sorted({(a[0], a[1]) for a in asked}) == sorted((m, r) for m in ("UK", "FR") for r in returns.REPORTS.values())
    db.expire_all()
    stored = {r.seller_sku: r for r in db.scalars(select(AmazonReturn))}
    assert stored["BPB-2P-O"].sku_id == orange.id  # same seller SKU
    assert stored["OTHER-SKU"].sku_id is not None  # matched by ASIN
    assert stored["FBM-1"].sku_id is None and stored["FBM-1"].channel == "fbm"
    # Synced again: replaced, not added.
    jobs._sync_returns_range(first, end)
    assert db.scalar(select(func.count()).select_from(AmazonReturn)) == 3


def test_no_fbm_report_is_skipped_but_other_failures_count(db, monkeypatch):
    seed(db)
    fake_reports(monkeypatch, {returns.FBA_RETURNS_REPORT: FBA_REPORT,
                               returns.FBM_RETURNS_REPORT: RuntimeError("report ended with status FATAL")})
    assert sum(jobs._sync_returns_range(date(2026, 9, 1), date(2026, 10, 2)).values()) == 2
    fake_reports(monkeypatch, {returns.FBA_RETURNS_REPORT: RuntimeError("throttled")})
    try:
        jobs._sync_returns_range(date(2026, 9, 1), date(2026, 10, 2))
    except RuntimeError as exc:
        assert "FR FBA: throttled" in str(exc)
        assert db.scalar(select(func.count()).select_from(AmazonReturn).where(AmazonReturn.channel == "fba")) == 2  # kept
    else:
        raise AssertionError("an FBA failure must fail the sync")


def test_returns_sync_covers_uk_and_fr_whatever_marketplaces_are_enabled(db, monkeypatch):
    seed(db)
    asked = fake_reports(monkeypatch, {})
    assert jobs._sync_returns() == 0
    assert sorted({a[0] for a in asked}) == ["FR", "UK"]  # ENABLED_MARKETPLACES is UK only in tests
    asked.clear()
    pauses = []
    jobs._backfill_returns(12, sleep=pauses.append)
    chunks = len(jobs.day_chunks(local_today() - timedelta(days=366), local_today() + timedelta(days=1)))
    assert len(asked) == 2 * chunks * 2  # 2 marketplaces × chunks × 2 reports
    assert len(pauses) == chunks - 1  # both marketplaces' reports are read together, chunk by chunk


def test_returns_page_and_sku_section(logged_in, db):
    orange, *_ = seed(db)
    today = local_today()
    add_sales(db, orange, "UK", 50, today - timedelta(days=2))
    add_return(db, orange, "UK", 2, today - timedelta(days=1), comment="Too small for our bread")
    db.commit()
    html = logged_in.get("/returns").text
    nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
    assert nav.index(">Orders<") < nav.index(">Shipments<") < nav.index(">Returns<")  # main menu order
    assert 'data-returns-card="UK"' in html and 'data-returns-card="FR"' not in html  # Amazon UK by default
    assert 'data-returns-card="FR"' in logged_in.get("/returns", params={"market": "ALL"}).text
    assert "4.0% of 50 sold" in html and "Too small for our bread" in html
    assert 'id="top-returned"' in html and 'id="breakdown-reasons"' in html and 'id="breakdown-dispositions"' in html
    assert "BPB-2P-O" in logged_in.get("/returns", params={"market": "UK", "days": 7, "sku": "bpb"}).text.split('id="returns-list"')[1]
    assert "data-return-row" not in logged_in.get("/returns", params={"market": "FR"}).text

    page = logged_in.get(f"/skus/{orange.id}").text
    section = page.split('id="sku-returns"')[1].split("</section>")[0]
    assert "4.0%" in section and "Too small for our bread" in section


def test_the_filters_sit_at_the_top_and_every_section_follows_them(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    today = local_today()
    add_sales(db, orange, "UK", 100, today - timedelta(days=2))
    add_sales(db, orange_fr, "UK", 50, today - timedelta(days=2))
    add_return(db, orange, "UK", 3, today - timedelta(days=1))                                   # defective
    add_return(db, orange, "UK", 1, today - timedelta(days=1), reason="CR-UNWANTED_ITEM", disposition="SELLABLE")
    add_return(db, orange_fr, "UK", 2, today - timedelta(days=2), reason="CR-UNWANTED_ITEM", disposition="SELLABLE")
    add_return(db, orange, "UK", 5, today - timedelta(days=60))                                  # outside 30 days
    db.commit()
    html = logged_in.get("/returns").text
    assert html.index('role="search"') < html.index('id="returns-summary"')  # filters first

    def sections(**params):
        page = logged_in.get("/returns", params=params).text.split('id="returns-body"')[1]
        card = page.split('data-returns-card="UK"')[1].split("</section>")[0]
        return {
            "returns": int(card.split("data-card-returns>")[1].split("<")[0]),
            "units": int(card.split("data-card-units>")[1].split("<")[0]),
            "rate": card.split("data-card-rate>")[1].split("<")[0],
            "top": page.split('id="top-returned"')[1].split("</section>")[0],
            "reasons": page.split('id="breakdown-reasons"')[1].split("</section>")[0],
            "conditions": page.split('id="breakdown-dispositions"')[1].split("</section>")[0],
            "rows": page.count("data-return-row"),
        }

    every = sections()
    assert (every["returns"], every["units"], every["rows"], every["rate"]) == (3, 6, 3, "4.0%")  # 6 of 150 sold
    assert "BPB-2P-O - Fr" in every["top"] and "Defective" in every["conditions"]
    # The SKU search: the cards, top SKUs, reasons, conditions and list all narrow to it.
    one = sections(sku=" - fr", days=30)
    assert (one["returns"], one["units"], one["rows"], one["rate"]) == (1, 2, 1, "4.0%")  # 2 of its 50 sold
    assert "BPB-2P-O - Fr" in one["top"] and "No longer needed" in one["reasons"] and "2 · 100%" in one["reasons"]
    assert "Defective" not in one["conditions"]
    # The reason: every section counts only those returns.
    unwanted = sections(reason="No longer needed")
    assert (unwanted["returns"], unwanted["units"], unwanted["rows"]) == (2, 3, 2)
    assert "Defective / doesn't work" not in unwanted["reasons"] and "Defective" not in unwanted["conditions"]
    assert "Sellable" in unwanted["conditions"] and "3 · 100%" in unwanted["reasons"]
    # The period: 90 days takes in the older return.
    assert sections(days=90)["units"] == 11
