"""eBay Promoted Listings (Marketing API reports, mocked): cost per sale to the exact item sold
(halo sales too), cost per click split by units, a listing in two campaigns, spend with no sales
kept, reconciliation with eBay's total, VAT, eBay's MST report days, caching, the hourly call
limit, the Finances API fallback, the scope, and who may ask for a read."""
import gzip
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

from app.ebay_models import EbayAdCampaign, EbayAdMonth, EbayAdSpend, EbayApiCall, EbayLineFee, EbayMapping, EbaySyncRun
from app.services import ebay, ebay_ads, ebay_reports as er

from .conftest import log_in, make_user, new_client
from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_ebay_reports import MONTH, sale
from .test_simple_catalogue import product

CAMPAIGNS = [
    {"campaignId": "G1", "campaignName": "General 5%", "campaignStatus": "RUNNING", "marketplaceId": "EBAY_GB",
     "fundingStrategy": {"fundingModel": "COST_PER_SALE", "bidPercentage": "5.0"}, "startDate": "2026-01-01T00:00:00.000Z"},
    {"campaignId": "P1", "campaignName": "Priority rugs", "campaignStatus": "RUNNING", "marketplaceId": "EBAY_GB",
     "fundingStrategy": {"fundingModel": "COST_PER_CLICK"}, "budget": {"daily": {"amount": {"value": "10.00", "currency": "GBP"}}}},
    {"campaignId": "P2", "campaignName": "Priority autumn", "campaignStatus": "ENDED", "marketplaceId": "EBAY_GB",
     "fundingStrategy": {"fundingModel": "COST_PER_CLICK"}, "budget": {"daily": {"amount": {"value": "5.00", "currency": "GBP"}}}},
    {"campaignId": "US1", "campaignName": "US only", "marketplaceId": "EBAY_US", "fundingStrategy": {"fundingModel": "COST_PER_CLICK"}},
]
CPS_HEAD = ["Transaction ID", "Listing ID", "Campaign ID", "Campaign name", "Sale type", "Ad fees", "Sales", "Sale amount"]
CPC_HEAD = ["Campaign ID", "Campaign name", "Listing ID", "cpc_impressions", "cpc_clicks", "cpc_attributed_sales",
            "cpc_sale_amount_listingsite_currency", "cpc_ad_fees_listingsite_currency"]


def tsv(head, rows, preamble=True):
    lines = (["Report: eBay Promoted Listings", ""] if preamble else []) + ["\t".join(head)] + ["\t".join(map(str, r)) for r in rows]
    return gzip.compress(("\n".join(lines) + "\n").encode())


class Response:
    def __init__(self, status=200, body=None, headers=None, content=b""):
        self.status_code, self._body, self.headers, self.content = status, body, headers or {}, content
        self.text = json.dumps(body) if body is not None else ""

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


class FakeEbay:
    """eBay's Marketing API: campaigns, report tasks (ready after `ready_after` polls) and reports."""

    def __init__(self, cps=(), cpc=(), ready_after=0, fail=()):
        self.reports = {"COST_PER_SALE": tsv(CPS_HEAD, cps), "COST_PER_CLICK": tsv(CPC_HEAD, cpc)}
        self.ready_after, self.fail, self.calls, self.tasks = ready_after, set(fail), [], {}

    def __call__(self, method, url, **kwargs):
        path = url.split(".ebay.com", 1)[1]
        self.calls.append((method, path, kwargs.get("json")))
        assert path.startswith("/sell/marketing/v1/"), path
        if path == "/sell/marketing/v1/ad_campaign":
            return Response(body={"campaigns": CAMPAIGNS, "total": len(CAMPAIGNS)})
        if method == "POST" and path == "/sell/marketing/v1/ad_report_task":
            funding = kwargs["json"]["fundingModels"][0]
            task = f"T{len(self.tasks) + 1}"
            self.tasks[task] = dict(funding=funding, polls=0, body=kwargs["json"])
            return Response(201, headers={"Location": f"https://api.sandbox.ebay.com/sell/marketing/v1/ad_report_task/{task}"})
        if path.startswith("/sell/marketing/v1/ad_report_task/"):
            task = self.tasks[path.rsplit("/", 1)[1]]
            task["polls"] += 1
            status = "FAILED" if task["funding"] in self.fail else "SUCCESS" if task["polls"] > self.ready_after else "PENDING"
            ref = "R" + path.rsplit("/", 1)[1]
            return Response(body={"reportTaskStatus": status, "reportHref": f"https://api.sandbox.ebay.com/sell/marketing/v1/ad_report/{ref}"})
        if path.startswith("/sell/marketing/v1/ad_report/R"):
            return Response(content=self.reports[self.tasks[path.rsplit("/R", 1)[1]]["funding"]])
        raise AssertionError(path)

    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


@pytest.fixture
def fake(monkeypatch, configured):
    def install(**kwargs):
        found = FakeEbay(**kwargs)
        monkeypatch.setattr(ebay.requests, "request", found)
        return found
    monkeypatch.setattr(ebay_ads, "POLL_SECONDS", 0)
    # MONTH is last month: final as soon as it has ended, so these tests don't depend on running
    # 72 hours into a month (the 72-hour rule itself: test_months_run_on_ebays_mountain_standard_time_days).
    monkeypatch.setattr(ebay_ads, "FINAL_AFTER", timedelta(0))
    return install


def listing(db, a, item, variations):
    """A listing with variations: [(sku, colour, master product or None)]."""
    _, rows = ebay.upsert_listing(db, a, dict(item_id=item, title="Listing", status="active",
                                              variations=[dict(sku=sku, attributes={"Colour": [colour]}) for sku, colour, _ in variations]))
    for row, (_, _, p) in zip(rows, variations):
        mapping = db.scalar(select(EbayMapping).where(EbayMapping.variation_id == row.id))
        mapping.product_id, mapping.status = (p.id, "confirmed") if p else (None, "unmapped")
    db.commit()
    return rows


def read(db, a, month=MONTH, force=False):
    run = EbaySyncRun(account_id=a.id, kind="ads", status="queued",
                      checkpoint=json.dumps({"month": month.strftime("%Y-%m"), "force": force}) if month else None)
    db.add(run)
    db.commit()
    assert ebay.sync(db, run), run.error
    return run


def shop(db):
    a = account(db)
    cover(a)
    red, blue, mat = product(db, "RUG-RED"), product(db, "RUG-BLUE"), product(db, "MAT")
    listing(db, a, "100", [("RUG-R", "Red", red), ("RUG-B", "Blue", blue)])
    listing(db, a, "200", [("MAT-1", "Grey", mat)])
    sale(db, a, "100", "RUG-R", 1, "20.00", 1)  # line L-100-1
    sale(db, a, "200", "MAT-1", 1, "10.00", 1)  # line L-200-1
    sale(db, a, "100", "RUG-B", 2, "20.00", 2)  # line L-100-2
    return a, red, blue, mat


def rows_by_sku(report):
    return {r.product.master_sku: r for r in report.rows}


def test_cost_per_sale_goes_to_the_item_sold_a_halo_sale_too(db, fake):
    a, red, blue, mat = shop(db)
    ebay_fake = fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00"),
                          # The buyer clicked the promoted rug (100) and bought the mat (200): a halo sale.
                          ("L-200-1", "100", "G1", "General 5%", "HALO", "0.50", "1", "10.00")])
    read(db, a)
    body = ebay_fake.posts()[0][2]
    assert body["reportType"] == "TRANSACTION_REPORT" and body["fundingModels"] == ["COST_PER_SALE"] and body["campaignIds"] == ["G1"]
    assert {d["dimensionKey"] for d in body["dimensions"]} == {"transaction_id", "listing_id", "campaign_id", "sale_type"}
    assert body["reportFormat"] == "TSV_GZIP" and body["marketplaceId"] == "EBAY_GB"
    report = er.monthly(db, MONTH, "ex")
    rows = rows_by_sku(report)
    [entry] = rows["RUG-RED"].ad_entries
    assert (entry.amount, entry.method, entry.variation, entry.terms) == (D("1.00"), "exact per sale", "Colour: Red", "Ad rate 5%")
    [halo] = rows["MAT"].ad_entries
    assert halo.amount == D("0.50") and halo.method.startswith("exact per sale (halo") and halo.listing == "100"
    assert rows["RUG-BLUE"].ad_entries == [] and rows["RUG-BLUE"].total.ad == 0
    assert rows["RUG-RED"].roas == D("20")  # £20.00 of sales for £1.00
    assert report.ads.cps_total == D("1.50") and report.ads.difference == 0


def test_cost_per_click_split_across_five_variations_by_units(db, fake):
    a = account(db)
    cover(a)
    products = [product(db, f"RUG-{n}") for n in range(5)]
    listing(db, a, "376346832042", [(f"V-{n}", f"Colour {n}", p) for n, p in enumerate(products)])
    for n in range(5):
        sale(db, a, "376346832042", f"V-{n}", n + 1, "15.00", n)  # 1 + 2 + 3 + 4 + 5 = 15 units
    ebay_fake = fake(cpc=[("P1", "Priority rugs", "376346832042", "5000", "300", "6", "90.00", "30.00")])
    read(db, a)
    body = [c[2] for c in ebay_fake.posts() if c[2]["fundingModels"] == ["COST_PER_CLICK"]][0]
    assert body["reportType"] == "CAMPAIGN_PERFORMANCE_REPORT" and body["campaignIds"] == ["P1", "P2"]
    assert [d["dimensionKey"] for d in body["dimensions"]] == ["campaign_id", "ad_group_id", "listing_id"]  # eBay's minimum set
    assert "cpc_ad_fees_listingsite_currency" in body["metricKeys"]
    report = er.monthly(db, MONTH, "ex")
    rows = rows_by_sku(report)
    for n in range(5):
        [entry] = rows[f"RUG-{n}"].ad_entries
        assert entry.amount == D("30.00") * (n + 1) / 15 and entry.method == "split by units across 5 variations"
        assert entry.share == D(n + 1) / 15 and (entry.clicks, entry.impressions, entry.listing_fee) == (300, 5000, D("30.00"))
        assert er.cents(rows[f"RUG-{n}"].total.ad / rows[f"RUG-{n}"].units) == D("2.00")  # £30 / 15 units
        assert entry.terms == "Daily budget £10.00"
    assert report.ads.cpc_total == D("30.00") and er.cents(report.ads.allocated) == D("30.00") and report.ads.difference == 0


def test_a_listing_in_two_campaigns_adds_up(db, fake):
    a, red, blue, mat = shop(db)
    fake(cpc=[("P1", "Priority rugs", "200", "100", "10", "1", "10.00", "4.00"),
              ("P2", "Priority autumn", "200", "50", "5", "0", "0", "1.50")])
    read(db, a)
    row = rows_by_sku(er.monthly(db, MONTH, "ex"))["MAT"]
    assert [(e.campaign, e.amount) for e in row.ad_entries] == [("Priority autumn", D("1.50")), ("Priority rugs", D("4.00"))]
    assert row.ad_fees == D("5.50") and row.total.ad == D("5.50")


def test_spend_with_no_sales_is_kept_and_the_total_reconciles(logged_in, db, fake):
    a, red, blue, mat = shop(db)
    listing(db, a, "300", [("LAMP", "White", product(db, "LAMP"))])  # promoted, nothing sold
    listing(db, a, "400", [("STRAY", "Black", None)])  # not linked to a master product
    sale(db, a, "400", "STRAY", 2, "8.00", 1)
    fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00")],
         cpc=[("P1", "Priority rugs", "300", "900", "12", "0", "0", "7.00"),
              ("P1", "Priority rugs", "400", "300", "9", "2", "16.00", "3.00"),
              ("P1", "Priority rugs", "100", "300", "9", "3", "60.00", "6.00")])
    read(db, a)
    report = er.monthly(db, MONTH, "ex")
    ads = report.ads
    assert (ads.cps_total, ads.cpc_total, ads.no_sales, ads.unlinked) == (D("1.00"), D("16.00"), D("7.00"), D("3.00"))
    assert er.cents(ads.allocated) == D("7.00") and ads.difference == 0  # 1.00 + 6.00 split red 1 : blue 2
    rows = rows_by_sku(report)
    assert er.cents(rows["RUG-BLUE"].ad_fees) == D("4.00") and er.cents(rows["RUG-RED"].ad_fees) == D("3.00")
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}", "vat": "ex"}).text
    summary = html.split("data-ad-summary")[1].split("</section>")[0]
    assert "£17.00" in summary and "Reconciled:" in summary and "Ad spend with no sales" in summary and "£7.00" in summary
    assert "No sales this month: listing 300, Priority rugs: £7.00" in summary and "Unlinked listing 400: £3.00" in summary
    assert "Provisional" not in summary  # last month: read after eBay's 72 hours
    breakdown = html.split(f'id="breakdown-{blue.id}"')[1].split("</dialog>")[0]
    assert "split by units across 2 variations" in breakdown and "Priority rugs" in breakdown and "ROAS" in breakdown
    assert "Ad spend" in html.split("data-monthly-report")[1].split("</thead>")[0]


def test_the_vat_toggle_adds_vat_to_ebays_ad_fees(db, fake):
    a, red, blue, mat = shop(db)
    fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00")])
    read(db, a)
    ex = rows_by_sku(er.monthly(db, MONTH, "ex"))["RUG-RED"]
    inc = rows_by_sku(er.monthly(db, MONTH, "inc"))["RUG-RED"]
    assert (ex.ad_spend, inc.ad_spend) == (D("1.00"), D("1.20"))  # eBay's fees exclude VAT
    assert inc.total.ad == D("1.20") and inc.total.total_cost - ex.total.total_cost > D("0.19")


def test_months_run_on_ebays_mountain_standard_time_days():
    september = date(2026, 9, 1)
    start, end = ebay_ads.window(september)
    assert (ebay_ads.stamp(start), ebay_ads.stamp(end)) == ("2026-09-01T00:00:00.000-07:00", "2026-10-01T00:00:00.000-07:00")
    assert ebay_ads.report_month(datetime(2026, 10, 1, 6, 59, tzinfo=UTC)) == september  # 30 Sept 23:59 MST
    assert ebay_ads.report_month(datetime(2026, 10, 1, 7, 0, tzinfo=UTC)) == date(2026, 10, 1)
    assert ebay_ads.report_month(datetime(2026, 9, 1, 3, 0, tzinfo=UTC)) == date(2026, 8, 1)  # 31 Aug 20:00 MST
    assert not ebay_ads.is_final(september, datetime(2026, 10, 4, 6, 59, tzinfo=UTC))
    assert ebay_ads.is_final(september, datetime(2026, 10, 4, 7, 0, tzinfo=UTC))  # 72 hours after the month
    body = ebay_ads._task_body(date(2026, 10, 1), datetime(2026, 10, 20, 12, 0, tzinfo=UTC), "TRANSACTION_REPORT", "COST_PER_SALE",
                               ["G1"], [("listing_id", [])], ["ad_fees"])
    assert body["dateFrom"] == "2026-10-01T00:00:00.000-07:00" and body["dateTo"] == "2026-10-20T04:59:00.000-07:00"  # never in the future


def test_finished_months_are_kept_the_current_one_read_once_a_day_and_the_hourly_limit(db, fake, monkeypatch):
    a, red, blue, mat = shop(db)
    ebay_fake = fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00")])
    read(db, a)
    record = db.scalar(select(EbayAdMonth))
    assert record.final and record.status == "done" and record.cps_source == "report"
    calls = len(ebay_fake.calls)
    read(db, a, force=True)  # a finished month: kept for good, not read again
    assert len(ebay_fake.calls) == calls
    # The current month: provisional, read at most once a day (unless asked).
    this_month = ebay_ads.report_month(datetime.now(UTC))
    read(db, a, month=this_month)
    current = db.scalar(select(EbayAdMonth).where(EbayAdMonth.month == this_month))
    assert not current.final and len(ebay_fake.calls) > calls
    read(db, a, month=None)  # the scheduled read: the 13 months before, never read yet (newest first)
    assert db.scalar(select(func.count(EbayAdMonth.id))) == 14
    calls = len(ebay_fake.calls)
    read(db, a, month=None)  # again the same day: nothing due
    assert len(ebay_fake.calls) == calls
    current.fetched_at = datetime.now(UTC) - timedelta(days=1, minutes=1)
    db.commit()
    read(db, a, month=this_month)
    assert len(ebay_fake.calls) > calls
    assert db.scalar(select(func.count(EbayApiCall.id))) == len(ebay_fake.calls)  # every call logged
    # eBay's hourly limit: stop before it, nothing called, carried on next time.
    current.fetched_at = datetime.now(UTC) - timedelta(days=2)
    db.add_all([EbayApiCall(api="marketing", called_at=datetime.now(UTC) - timedelta(minutes=5)) for _ in range(200)])
    db.commit()
    calls = len(ebay_fake.calls)
    run = read(db, a, month=this_month)
    assert len(ebay_fake.calls) == calls and "200 ad report calls an hour" in json.loads(run.summary)["note"]


def test_a_report_still_being_prepared_is_collected_next_time_not_asked_twice(db, fake, monkeypatch):
    a, red, blue, mat = shop(db)
    monkeypatch.setattr(ebay_ads, "POLLS", 2)
    ebay_fake = fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00")], ready_after=3)
    read(db, a)
    record = db.scalar(select(EbayAdMonth))
    assert record.status == "pending" and json.loads(record.pending_tasks) == {"COST_PER_SALE:0": "T1", "COST_PER_CLICK:0": "T2"}
    assert not er.monthly(db, MONTH).ads.available
    read(db, a)
    assert len(ebay_fake.posts()) == 2 and db.scalar(select(EbayAdMonth)).status == "done"
    assert db.scalar(select(func.count(EbayAdSpend.id))) == 1


def test_without_the_per_sale_report_the_finances_api_fees_are_used(db, fake):
    a, red, blue, mat = shop(db)
    db.add(EbayLineFee(account_id=a.id, order_ref="O-100-1", line_ref="L-100-1", final_value_fee=D("2.60"), ad_fee=D("0.80")))
    db.commit()
    fake(fail={"COST_PER_SALE"})
    read(db, a)
    record = db.scalar(select(EbayAdMonth))
    assert record.cps_source == "finances" and "Finances API" in record.error
    report = er.monthly(db, MONTH, "ex")
    assert report.ads.cps_total == D("0.80") and rows_by_sku(report)["RUG-RED"].ad_fees == D("0.80") and report.ads.difference == 0


def test_without_the_marketing_scope_nothing_is_called_and_the_page_says_reconnect(logged_in, db, fake):
    a, red, blue, mat = shop(db)
    a.scopes = " ".join(s for s in ebay.SCOPES.split() if s != ebay.MARKETING_SCOPE)
    db.commit()
    ebay_fake = fake()
    run = read(db, a)
    assert ebay_fake.calls == [] and "Reconnect eBay" in json.loads(run.summary)["skipped"] and a.status == "connected"
    assert "data-ads-reconnect" in logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert "Sync Ads" not in logged_in.get("/accounts/ebay").text


def test_a_refused_report_doesnt_ask_for_a_reconnect(db, fake, monkeypatch):
    a, red, blue, mat = shop(db)
    monkeypatch.setattr(ebay.requests, "request", lambda method, url, **kw: Response(403, body={"errors": [{"errorId": 35001}]}))
    run = EbaySyncRun(account_id=a.id, kind="ads", status="queued", checkpoint=json.dumps({"month": MONTH.strftime("%Y-%m")}))
    db.add(run)
    db.commit()
    assert not ebay.sync(db, run)
    db.refresh(a)
    assert a.status == "connected" and db.scalar(select(EbayAdMonth)).status == "failed"


@pytest.mark.parametrize("role,status", [("super_admin", 303), ("admin", 403)])
def test_who_may_ask_for_a_read(db, configured, role, status):
    a = account(db)
    make_user(db, f"{role}@example.com", role=role)
    client = log_in(new_client(), f"{role}@example.com")
    response = client.post("/reports/ebay/monthly/ads", data={"month": MONTH.strftime("%Y-%m")}, follow_redirects=False)
    assert response.status_code == status
    if status == 303:
        run = db.scalar(select(EbaySyncRun).where(EbaySyncRun.kind == "ads"))
        assert json.loads(run.checkpoint) == {"month": MONTH.strftime("%Y-%m"), "force": True} and run.account_id == a.id


def test_campaigns_and_reports_keep_no_buyer_details(db, fake):
    a, red, blue, mat = shop(db)
    fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00")])
    read(db, a)
    campaign = db.scalar(select(EbayAdCampaign).where(EbayAdCampaign.campaign_ref == "G1"))
    assert (campaign.name, campaign.funding_model, campaign.bid_percentage) == ("General 5%", "COST_PER_SALE", D("5.0"))
    from .test_ebay_privacy import everything_stored
    stored = everything_stored(db)
    assert "buyer" not in stored.lower()


def test_the_server_command_reads_a_month_and_prints_the_reconciliation(db, fake, capsys):
    from scripts import ebay_ads as command
    a, red, blue, mat = shop(db)
    fake(cps=[("L-100-1", "100", "G1", "General 5%", "DIRECT", "1.00", "1", "20.00")],
         cpc=[("P1", "Priority rugs", "999", "10", "1", "0", "0", "2.00")])
    assert command.main([MONTH.strftime("%Y-%m")]) == 0
    out = capsys.readouterr().out
    assert "(final)" in out and "cost per sale £1.00 (report)" in out and "cost per click £2.00" in out
    assert "eBay total £3.00 = master products £1.00 + unlinked listings £0.00 + no sales £2.00 -> reconciled" in out
    assert command.main(["2026-13"]) == 2 and command.main(["2999-01"]) == 2


def test_a_refused_call_is_named_with_ebays_status_and_error_ids(db, fake, monkeypatch):
    """Campaigns read, but eBay refuses to create the reports: the error says which call, the
    HTTP status and eBay's error IDs, for both report types."""
    a, red, blue, mat = shop(db)
    ebay_fake = fake()

    def refuse_reports(method, url, **kwargs):
        if method == "POST":
            ebay_fake.calls.append((method, url, kwargs.get("json")))
            return Response(403, body={"errors": [{"errorId": 1100, "message": "Access denied v^1.1#i^1#" + "A" * 60}]})
        return ebay_fake(method, url, **kwargs)
    monkeypatch.setattr(ebay.requests, "request", refuse_reports)
    run = EbaySyncRun(account_id=a.id, kind="ads", status="queued", checkpoint=json.dumps({"month": MONTH.strftime("%Y-%m")}))
    db.add(run)
    db.commit()
    assert not ebay.sync(db, run)
    db.refresh(run)
    assert run.error.startswith("Asking for a report (createReportTask) failed (HTTP 403, eBay error 1100)")
    error = db.scalar(select(EbayAdMonth)).error
    assert error.count("createReportTask") == 2 and "eBay says: 1100: Access denied" in error  # eBay's reason, for report calls
    assert "A" * 40 not in error and "[…]" in error  # anything token-like is blanked
    db.refresh(a)
    assert a.status == "connected"


def test_nothing_that_could_change_a_campaign_is_ever_sent(db, fake):
    a = account(db)
    ebay_fake = fake()
    client = ebay.Client(db, a)
    for method, path in [("POST", "/ad_campaign"), ("PUT", "/ad_campaign/G1"), ("DELETE", "/ad_report_task/T1"),
                         ("POST", "/ad_campaign/G1/pause"), ("POST", "/bulk_create_ads_by_listing_id")]:
        with pytest.raises(ebay.EbayError, match="Only reading"):
            ebay_ads.call(db, client, method, path, json={})
    assert ebay_fake.calls == []
    assert ebay.MARKETING_SCOPE.endswith("/sell.marketing") and ebay.MARKETING_SCOPE in ebay.SCOPES.split()
    # An account connected with only the read-only scope must reconnect.
    a.scopes = " ".join(s for s in ebay.SCOPES.split() if s != ebay.MARKETING_SCOPE) + " https://api.ebay.com/oauth/api_scope/sell.marketing.readonly"
    assert not ebay_ads.has_scope(a)


def test_ebays_reason_for_a_refused_report_is_shown_and_the_page_shows_the_month(logged_in, db, fake, monkeypatch):
    a, red, blue, mat = shop(db)
    ebay_fake = fake()

    def refuse(method, url, **kwargs):
        if method == "POST" and kwargs["json"]["fundingModels"] == ["COST_PER_CLICK"]:
            return Response(400, body={"errors": [{"errorId": 35119, "message": "The metric key 'cpc_x' is not supported.",
                                                   "parameters": [{"name": "metricKeys", "value": "cpc_x"}]}]})
        return ebay_fake(method, url, **kwargs)
    monkeypatch.setattr(ebay.requests, "request", refuse)
    run = EbaySyncRun(account_id=a.id, kind="ads", status="queued", checkpoint=json.dumps({"month": MONTH.strftime("%Y-%m"), "force": True}))
    db.add(run)
    db.commit()
    assert not ebay.sync(db, run)
    db.refresh(run)
    assert run.error == ("Asking for a report (createReportTask) failed (HTTP 400, eBay error 35119): "
                         "eBay says: 35119: The metric key 'cpc_x' is not supported. (cpc_x)")
    page = logged_in.get("/accounts/ebay").text
    assert f"Month: {MONTH:%Y-%m}" in page and "History imported through {" not in page


def test_the_metadata_command_lists_what_ebay_offers(db, fake, monkeypatch, capsys):
    from scripts import ebay_ads as command
    a = account(db)
    answer = {"reportType": "CAMPAIGN_PERFORMANCE_REPORT", "dimensionMetadata": [{"dimensionKey": "listing_id", "annotationKeys": ["listing_title"]}],
              "metricMetadata": [{"metricKey": "cpc_clicks"}]}
    monkeypatch.setattr(ebay.requests, "request", lambda method, url, **kw: Response(body=answer))
    assert command.main(["--metadata"]) == 0
    out = capsys.readouterr().out
    assert 'dimensions: listing_id ["listing_title"]' in out and "metrics: cpc_clicks" in out
