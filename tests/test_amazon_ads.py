"""Amazon Ads API: settings, the Advertising tab's states, connecting (Login with Amazon, the
callback, encrypted tokens, profiles), the daily reports (SP by SKU, SB / SD by campaign), the
sync, and Profit & Loss using each SKU's own ad spend once it covers the period."""
import gzip
import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import func, select

from app.amazon_ads_models import AmazonAdsConnection, AmazonAdsDaily, AmazonAdsProfile
from app.config import get_settings
from app.services import amazon_ads, manual_sync, pnl

from .test_reports import filters, shop  # noqa: F401  (shop: a fixture)

KEY = Fernet.generate_key().decode()


@pytest.fixture
def ads_keys(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "amazon_ads_client_id", SecretStr("amzn1.application-oa2-client.test"))
    monkeypatch.setattr(settings, "amazon_ads_client_secret", SecretStr("not-a-real-secret"))
    monkeypatch.setattr(settings, "amazon_ads_token_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "app_base_url", "https://dev.inventory.homiely.com")
    return settings


class Response:
    def __init__(self, data=None, status=200, content=b""):
        self.data, self.status_code, self.content, self.headers, self.text = data, status, content, {}, json.dumps(data)

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


class FakeAmazon:
    """The Ads API: profiles, report creation, status, and the gzip download."""

    def __init__(self, reports):
        self.reports, self.asked = reports, []

    def request(self, method, url, headers=None, **kwargs):
        path = url.replace(amazon_ads.API, "")
        self.asked.append((method, path, headers.get("Amazon-Advertising-API-Scope")))
        if path == "/v2/profiles":
            return Response([{"profileId": 111, "countryCode": "UK", "currencyCode": "GBP", "accountInfo": {"name": "Homiely", "type": "seller"}},
                             {"profileId": 222, "countryCode": "FR", "currencyCode": "EUR", "accountInfo": {"name": "Homiely FR", "type": "seller"}},
                             {"profileId": 333, "countryCode": "DE", "currencyCode": "EUR", "accountInfo": {"type": "seller"}}])
        if method == "POST" and path == "/reporting/reports":
            kind = {"spAdvertisedProduct": "SP", "sbCampaigns": "SB", "sdCampaigns": "SD",
                    "spSearchTerm": "ST"}[kwargs["json"]["configuration"]["reportTypeId"]]
            body = kwargs["json"]
            days = (date.fromisoformat(body["endDate"]) - date.fromisoformat(body["startDate"])).days + 1
            if days > 31:  # what Amazon says
                return Response({"code": "400", "detail": f"startDate to endDate range ({days} days) must not exceed maximum range (31 days)"}, 400)
            if kind not in self.reports and kind != "ST":  # search terms: none unless a test gives some
                return Response({"code": "UNAUTHORIZED"}, 403)
            return Response({"reportId": kind})
        if path.startswith("/reporting/reports/"):
            return Response({"status": "COMPLETED", "url": "https://download.example/" + path.rsplit("/", 1)[1]})
        raise AssertionError(path)

    def get(self, url, timeout=None):
        return Response(content=gzip.compress(json.dumps(self.reports.get(url.rsplit("/", 1)[1], [])).encode()))


def connect(db, monkeypatch, fake):
    monkeypatch.setattr(amazon_ads, "_token", lambda data: {"refresh_token": "Atzr|secret-refresh", "access_token": "Atza|access",
                                                            "expires": 9e12})
    monkeypatch.setattr(amazon_ads.requests, "Session", lambda: fake)
    conn = amazon_ads.connect(db, "the-code", "Olivia Owner")
    db.commit()
    return conn


SP = [{"date": "2026-09-10", "advertisedSku": "AMZ-OVAL", "advertisedAsin": "B0OVAL0001", "impressions": 1000, "clicks": 40,
       "cost": 12.5, "sales7d": 96, "purchases7d": 8, "unitsSoldClicks7d": 8},
      {"date": "2026-09-20", "advertisedSku": "AMZ-ROUND", "advertisedAsin": "B0ROUND001", "impressions": 500, "clicks": 10,
       "cost": 4.25, "sales7d": 12, "purchases7d": 1, "unitsSoldClicks7d": 1}]
SB = [{"date": "2026-09-12", "campaignName": "Brand baskets", "impressions": 300, "clicks": 6, "cost": 3, "sales": 24,
       "purchases": 2, "unitsSold": 2}]


def test_not_set_up_then_not_connected(logged_in, db, monkeypatch):
    settings = get_settings()
    for name in ("amazon_ads_client_id", "amazon_ads_client_secret", "amazon_ads_token_key"):  # blank even where the server's .env has keys
        monkeypatch.setattr(settings, name, SecretStr(""))
    page = logged_in.get("/reports/amazon/advertising").text
    assert 'data-ads-state="not-configured"' in page and "not connected" in page and "Coming soon" not in page
    assert 'data-ads-state="not-configured"' in logged_in.get("/accounts/amazon").text
    monkeypatch.setattr(settings, "amazon_ads_client_id", SecretStr("x"))
    monkeypatch.setattr(settings, "amazon_ads_client_secret", SecretStr("y"))
    monkeypatch.setattr(settings, "amazon_ads_token_key", SecretStr(KEY))
    page = logged_in.get("/reports/amazon/advertising").text  # the figures' page: no Connect button, a link
    assert 'data-ads-state="not-connected"' in page and "Connect Amazon Ads" not in page and 'href="/accounts/amazon#ads"' in page
    page = logged_in.get("/accounts/amazon").text
    assert 'data-ads-state="not-connected"' in page and "Connect Amazon Ads" in page


def test_settings_need_both_keys_and_a_token_key(monkeypatch):
    from app.config import Settings
    for name in ("AMAZON_ADS_CLIENT_ID", "AMAZON_ADS_CLIENT_SECRET", "AMAZON_ADS_TOKEN_KEY"):  # the server's own keys
        monkeypatch.delenv(name, raising=False)
    base = dict(database_url="sqlite://", app_env="dev", secret_key="x" * 40, app_domain="dev.inventory.homiely.com")
    with pytest.raises(ValueError, match="together"):
        Settings(_env_file=None, **base, amazon_ads_client_id="id")
    with pytest.raises(ValueError, match="AMAZON_ADS_TOKEN_KEY"):
        Settings(_env_file=None, **base, amazon_ads_client_id="id", amazon_ads_client_secret="secret", amazon_ads_token_key="nope")
    assert Settings(_env_file=None, **base, amazon_ads_client_id="id", amazon_ads_client_secret="s", amazon_ads_token_key=KEY).amazon_ads_configured


def test_connect_goes_to_amazon_and_back_to_the_exact_callback(logged_in, as_admin, db, ads_keys, monkeypatch):
    assert as_admin.post("/amazon-ads/connect", follow_redirects=False).status_code == 403  # super admins only
    response = logged_in.post("/amazon-ads/connect", follow_redirects=False)
    target = urlparse(response.headers["location"])
    query = parse_qs(target.query)
    assert target.netloc == "eu.account.amazon.com" and query["scope"] == ["advertising::campaign_management"]
    assert query["redirect_uri"] == ["https://dev.inventory.homiely.com/amazon-ads/callback"]
    assert logged_in.get("/amazon-ads/callback?code=x&state=forged").status_code == 400  # not the state we sent (and it's spent)
    query = parse_qs(urlparse(logged_in.post("/amazon-ads/connect", follow_redirects=False).headers["location"]).query)
    fake = FakeAmazon({"SP": SP})
    monkeypatch.setattr(amazon_ads, "_token", lambda data: {"refresh_token": "Atzr|secret-refresh", "access_token": "Atza|access",
                                                            "expires": 9e12})
    monkeypatch.setattr(amazon_ads.requests, "Session", lambda: fake)
    back = logged_in.get(f"/amazon-ads/callback?code=the-code&state={query['state'][0]}", follow_redirects=False)
    assert back.status_code == 303 and back.headers["location"] == "/accounts/amazon#ads"
    conn = db.scalar(select(AmazonAdsConnection))
    assert conn.status == "connected" and "secret-refresh" not in conn.tokens  # encrypted
    assert amazon_ads.unseal(conn.tokens)["refresh_token"] == "Atzr|secret-refresh"
    chosen = {p.marketplace: p.profile_id for p in db.scalars(select(AmazonAdsProfile)) if p.selected}
    assert chosen == {"UK": 111, "FR": 222}  # the one seller profile of each, chosen; Germany not
    page = logged_in.get("/accounts/amazon").text
    assert 'data-ads-state="connected"' in page and "data-ads-profiles" in page
    assert "Sync Amazon Ads now" in page and "Daily 09:20" in page  # production: its schedule, and Sync now too
    assert "secret-refresh" not in page and "Atza|access" not in page
    figures = logged_in.get("/reports/amazon/advertising").text
    assert 'data-ads-state="connected"' in figures and "data-ads-profiles" not in figures and "Sync Amazon Ads now" not in figures
    # The same state can't be used twice.
    assert logged_in.get(f"/amazon-ads/callback?code=the-code&state={query['state'][0]}").status_code == 400


def test_reports_sync_and_the_advertising_tab(logged_in, db, ads_keys, monkeypatch, shop):  # noqa: F811
    fake = FakeAmazon({"SP": SP, "SB": SB})
    connect(db, monkeypatch, fake)
    result = amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    assert result.rows == 3 + 3 and result.problems == []  # UK and FR each: 2 SP rows + 1 SB; SD isn't on the profiles
    uk = amazon_ads.profile_for(db, "UK")
    assert uk.synced_from == date(2026, 7, 3) and uk.synced_to == date(2026, 9, 30)  # the first sync: 90 days
    assert ("POST", "/reporting/reports", "111") in fake.asked
    row = db.scalar(select(AmazonAdsDaily).where(AmazonAdsDaily.profile_id == uk.id, AmazonAdsDaily.seller_sku == "AMZ-OVAL"))
    assert row.cost == D("12.50") and row.sales == D("96.00") and row.orders == 8 and row.currency == "GBP"
    # Again: the last 14 days are replaced, not added twice.
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    assert db.scalar(select(AmazonAdsDaily).where(AmazonAdsDaily.profile_id == uk.id, AmazonAdsDaily.seller_sku == "AMZ-OVAL")).id
    assert len(db.scalars(select(AmazonAdsDaily).where(AmazonAdsDaily.profile_id == uk.id)).all()) == 3
    summary = amazon_ads.summary(db, "UK", date(2026, 9, 1), date(2026, 9, 30))
    assert summary.total.cost == D("19.75") and summary.total.sales == D("132") and round(summary.total.acos, 2) == D("14.96")
    page = logged_in.get("/reports/amazon/advertising?period=custom&start=01/09/2026&end=30/09/2026").text
    assert "data-ads-kpis" in page and "£19.75" in page and "AMZ-OVAL" in page and "Brand baskets (SB)" in page
    # TACoS next to ACoS: the spend over every sale of the period (Profit & Loss, excluding VAT).
    assert 'data-ads-kpi="TACoS"' in page and page.index('data-ads-kpi="ACoS"') < page.index('data-ads-kpi="TACoS"')
    assert "max-w-none" in page and "data-ads-custom" in page  # full width; custom dates too



def test_advertising_says_what_includes_vat_and_has_tacos_in_every_table(logged_in, db, ads_keys, monkeypatch, shop):  # noqa: F811
    from app.models import DailySales
    connect(db, monkeypatch, FakeAmazon({"SP": SP, "SB": SB}))
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    # Every order placed (ads and organic), from the orders report: £168 including VAT, £140 excluding.
    for sku, revenue, orders in ((shop["a"], "120.00", 10), (shop["c"], "48.00", 4)):
        db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace="UK", date=date(2026, 9, 10), units=orders,
                          orders=orders, revenue=D(revenue), currency="GBP"))
    db.commit()
    page = logged_in.get("/reports/amazon/advertising?period=custom&start=01/09/2026&end=30/09/2026").text
    # No VAT switch: the figures as Amazon reports them (Seller Central), each card's ⓘ saying which way.
    assert 'name="vat"' not in page and "data-ads-vat" not in page
    assert "£132.00" in page and "£19.75" in page and "15.0%</p>" in page and "data-ads-how" in page
    kpis = page.split("data-ads-kpis")[1].split("data-ads-table")[0]
    assert "Excluding VAT. What the ads cost" in kpis and "Including VAT. Sales Amazon attributes" in kpis
    assert "Excluding VAT. Cost per click" in kpis
    # TACoS: spend ÷ total sales excluding VAT (£19.75 ÷ £140), the orders placed as Seller Central counts them.
    tile = lambda name: kpis.split(f'data-ads-kpi="{name}"')[1].split("</div>")[0]  # noqa: E731
    assert "14.1%</p>" in tile("TACoS") and "£140.00" in tile("TACoS")
    assert "£168.00</p>" in tile("Total sales") and "Excluding VAT: £140.00" in tile("Total sales")
    assert ">11</p>" in tile("Ad orders") and ">14</p>" in tile("Total orders") and ">11</p>" in tile("Ad units")
    assert 'data-ads-kpi="Orders"' not in kpis and 'data-ads-kpi="Units"' not in kpis
    # TACoS in every table: an ad type or campaign over the account's sales, a SKU over its own.
    tables = page.split('data-ads-table="product"')[1]
    assert "About TACoS" in tables and "<th>Ad orders</th><th>Total orders</th><th>Ad units</th>" in tables
    cells = re.findall(r"data-tacos>([^<]*)<", tables)
    assert len(cells) == 5 and cells[0] != "–"
    sku_table = page.split('data-ads-table="sku"')[1].split("</table>")[0]
    oval = sku_table.split("AMZ-OVAL</td>")[1].split("</tr>")[0]  # £12.50 ÷ its own £100
    assert "12.5%" in oval and "data-total-orders>10<" in oval


def test_profit_and_loss_says_when_amazon_ads_doesnt_reach_back_to_the_period(logged_in, db, ads_keys, monkeypatch, shop):  # noqa: F811
    connect(db, monkeypatch, FakeAmazon({"SP": SP, "SB": SB}))
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)  # loaded from 3 July
    db.commit()
    page = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/06/2026&end=30/09/2026").text
    assert "data-ads-not-loaded" in page and "loaded from 03/07/2026 only" in page and "Sync now" in page
    page = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026").text
    assert "data-ads-not-loaded" not in page  # covered: each SKU's own spend from Amazon Ads

def test_profit_and_loss_uses_each_skus_own_ad_spend(db, ads_keys, monkeypatch, shop):  # noqa: F811
    before = pnl.build(db, filters())
    assert before.ads_estimated and before.total.ads == D("-36.00")
    fake = FakeAmazon({"SP": SP, "SB": SB})
    connect(db, monkeypatch, fake)
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    for vat, factor in (("incl", D("1.2")), ("excl", D("1"))):
        report = pnl.build(db, filters(vat=vat))
        rows = {r.key: r for r in report.rows}
        assert report.ads_from_api and not report.ads_estimated
        assert rows[f"m{shop['oval'].id}"].ads == -(D("12.50") * factor).quantize(D("0.01"))
        assert rows[f"m{shop['round'].id}"].ads == -(D("4.25") * factor).quantize(D("0.01"))
        assert rows["unallocated"].ads == -(D("3") * factor).quantize(D("0.01"))  # Sponsored Brands: account-level
        assert report.total.ads == -(D("19.75") * factor).quantize(D("0.01"))  # Amazon's £36 charge replaced, not added
        # The Breakdown names each ad type (Sponsored Brands and Display apart, not lumped together).
        assert {name for name, _ in report.charge_types["advertising"]} == {"Amazon Ads: Sponsored Products", "Amazon Ads: Sponsored Brands"}
    # A period before the reports were loaded: still estimated.
    early = pnl.build(db, filters(start=date(2026, 7, 1), end=date(2026, 9, 30)))
    assert early.ads_estimated and not early.ads_from_api


def test_a_refused_refresh_asks_to_connect_again(db, ads_keys, monkeypatch):
    conn = AmazonAdsConnection(status="connected", tokens=amazon_ads.seal({"refresh_token": "r", "access_token": "a", "expires": 0}))
    db.add(conn)
    db.commit()

    def refused(data):
        raise amazon_ads.AdsError("Amazon refused the Ads authorisation (400 invalid_grant).")
    monkeypatch.setattr(amazon_ads, "_token", refused)
    with pytest.raises(amazon_ads.AdsError):
        amazon_ads.Client(db).access_token()
    assert conn.status == "reconnect_required" and not amazon_ads.connected(db)


def test_a_long_period_is_asked_for_in_parts_of_31_days_at_most():
    assert amazon_ads.windows(date(2026, 7, 3), date(2026, 9, 30)) == [
        (date(2026, 7, 3), date(2026, 8, 2)), (date(2026, 8, 3), date(2026, 9, 2)), (date(2026, 9, 3), date(2026, 9, 30))]
    assert amazon_ads.windows(date(2026, 9, 17), date(2026, 9, 30)) == [(date(2026, 9, 17), date(2026, 9, 30))]


SD = [{"date": "2026-09-15", "campaignName": "Display baskets", "impressions": 900, "clicks": 9, "cost": 5, "sales": 30,
       "purchases": 2, "unitsSold": 2}]


class ShortKeepAmazon(FakeAmazon):
    """Like production on 8 December 2026: Sponsored Brands / Display refused (400) for a period
    starting more than 60 days before 1 October 2026."""

    def __init__(self, reports, keep_from=date(2026, 8, 2)):
        super().__init__(reports)
        self.keep_from = keep_from

    def request(self, method, url, headers=None, **kwargs):
        body = kwargs.get("json") or {}
        kind = body.get("configuration", {}).get("reportTypeId")
        if method == "POST" and kind in ("sbCampaigns", "sdCampaigns") and date.fromisoformat(body["startDate"]) < self.keep_from:
            self.asked.append((method, url.replace(amazon_ads.API, ""), headers.get("Amazon-Advertising-API-Scope")))
            return Response({"code": "400", "detail": "startDate is out of the retention period"}, 400)
        return super().request(method, url, headers=headers, **kwargs)


def reports_asked(db, kind):
    from app.amazon_ads_models import AmazonAdsReport
    return sorted((r.start, r.end) for r in db.scalars(select(AmazonAdsReport).where(
        AmazonAdsReport.ad_product == kind, AmazonAdsReport.profile_id == amazon_ads.profile_for(db, "UK").id)))


def test_sponsored_brands_and_display_load_the_days_amazon_keeps_on_a_90_day_first_sync(db, ads_keys, monkeypatch):
    fake = ShortKeepAmazon({"SP": SP, "SB": SB, "SD": SD})
    connect(db, monkeypatch, fake)
    result = amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    assert result.problems == []  # the refused old part isn't a problem
    newer = [(date(2026, 8, 3), date(2026, 9, 2)), (date(2026, 9, 3), date(2026, 9, 30))]
    assert reports_asked(db, "SP") == [(date(2026, 7, 3), date(2026, 8, 2))] + newer
    assert reports_asked(db, "SB") == newer and reports_asked(db, "SD") == newer  # before: none at all
    uk = amazon_ads.profile_for(db, "UK")
    costs = {r.ad_product: r.cost for r in db.scalars(select(AmazonAdsDaily).where(AmazonAdsDaily.profile_id == uk.id))
             if r.ad_product != "SP"}
    assert costs == {"SB": D("3.00"), "SD": D("5.00")}


def a_day_later(db):
    """The reports asked for so far, as if asked a day ago (not "made in the last 12 hours")."""
    from app.amazon_ads_models import AmazonAdsReport
    for report in db.scalars(select(AmazonAdsReport)):
        report.asked_at = datetime.now(UTC) - timedelta(days=1)
    db.commit()


def test_sponsored_brands_and_display_never_loaded_go_back_as_far_as_the_first_sync(db, ads_keys, monkeypatch):
    # Production after v0.9.0: Sponsored Products loaded for 90 days, Brands / Display never.
    fake = FakeAmazon({"SP": SP})
    connect(db, monkeypatch, fake)
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    assert reports_asked(db, "SB") == [] and amazon_ads.profile_for(db, "UK").synced_from == date(2026, 7, 3)
    a_day_later(db)
    # Before v0.9.1 is deployed, that morning's daily sync loaded SB's last 14 days: that isn't
    # "loaded", and being in the last 12 hours doesn't hold the back-fill up.
    from app.amazon_ads_models import AmazonAdsReport
    db.add(AmazonAdsReport(profile_id=amazon_ads.profile_for(db, "UK").id, ad_product="SB", start=date(2026, 9, 17),
                           end=date(2026, 9, 30), report_id="daily", batch="d", status="done", rows=0,
                           asked_at=datetime.now(UTC), finished_at=datetime.now(UTC)))
    db.commit()
    # The sync after v0.9.1 is deployed: SP the last 14 days; SB / SD as far back as Amazon keeps.
    fake = ShortKeepAmazon({"SP": SP, "SB": SB, "SD": SD})
    monkeypatch.setattr(amazon_ads.requests, "Session", lambda: fake)
    result = amazon_ads.sync(db, date(2026, 10, 2), sleep=lambda s: None)
    db.commit()
    assert result.problems == []
    assert reports_asked(db, "SP")[-1] == (date(2026, 9, 18), date(2026, 10, 1))
    newer = [(date(2026, 8, 4), date(2026, 9, 3)), (date(2026, 9, 4), date(2026, 10, 1))]
    assert reports_asked(db, "SB") == sorted(newer + [(date(2026, 9, 17), date(2026, 9, 30))]) and reports_asked(db, "SD") == newer
    # Once loaded, just the last 14 days like SP.
    a_day_later(db)
    amazon_ads.sync(db, date(2026, 10, 3), sleep=lambda s: None)
    db.commit()
    assert reports_asked(db, "SD")[-1] == (date(2026, 9, 19), date(2026, 10, 2))


def test_a_profile_without_sponsored_brands_is_asked_once_and_not_a_problem(db, ads_keys, monkeypatch):
    fake = ShortKeepAmazon({"SP": SP})  # SB / SD: 400 for old parts, 403 for recent ones (none on the profile)
    connect(db, monkeypatch, fake)
    result = amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    assert result.problems == [] and reports_asked(db, "SB") == [] and reports_asked(db, "SD") == []
    uk_posts = [a for a in fake.asked if a[:2] == ("POST", "/reporting/reports") and a[2] == "111"]
    assert len(uk_posts) == 3 + 2 + 2 + 3  # SP 3 parts; SB and SD: the old part refused, then the next, then stopped; search terms 3


def test_dev_loads_5_weeks_the_first_time(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    assert amazon_ads.first_days() == 35  # "Last 30 days" can be compared with Amazon
    monkeypatch.setattr(get_settings(), "app_env", "prod")
    assert amazon_ads.first_days() == 90


class SlowAmazon(FakeAmazon):
    """Each report "IN_PROGRESS" for its first two status checks."""

    def __init__(self, reports):
        super().__init__(reports)
        self.checks = {}

    def request(self, method, url, headers=None, **kwargs):
        path = url.replace(amazon_ads.API, "")
        if method == "POST" and path == "/reporting/reports":
            made = super().request(method, url, headers=headers, **kwargs)
            if made.status_code == 200:  # an ID per report (kind and period)
                made.data = {"reportId": f"{made.data['reportId']}~{kwargs['json']['startDate']}"}
            return made
        if path.startswith("/reporting/reports/"):
            self.asked.append((method, path, headers.get("Amazon-Advertising-API-Scope")))
            key = (path, headers.get("Amazon-Advertising-API-Scope"))
            self.checks[key] = self.checks.get(key, 0) + 1
            if self.checks[key] <= 2:
                return Response({"status": "IN_PROGRESS"})
            return Response({"status": "COMPLETED", "url": "https://download.example/" + path.rsplit("/", 1)[1]})
        return super().request(method, url, headers=headers, **kwargs)

    def get(self, url, timeout=None):
        return super().get(url.split("~")[0], timeout)


def test_every_report_is_asked_for_first_then_collected_when_ready(db, ads_keys, monkeypatch):
    fake = SlowAmazon({"SP": SP, "SB": SB})
    connect(db, monkeypatch, fake)
    waits = []
    result = amazon_ads.sync(db, date(2026, 10, 1), sleep=waits.append)
    db.commit()
    assert result.problems == [] and result.rows == 6 and result.pending == 0
    posts = [i for i, a in enumerate(fake.asked) if a[:2] == ("POST", "/reporting/reports")]
    gets = [i for i, a in enumerate(fake.asked) if a[0] == "GET" and a[1].startswith("/reporting/reports/")]
    assert max(posts) < min(gets)  # all asked for before any is checked
    assert len(waits) == 3  # waited for them together, not one after another
    assert amazon_ads.profile_for(db, "UK").synced_from is not None


def test_a_slow_report_is_collected_later_never_asked_for_twice(db, ads_keys, monkeypatch):
    from app.amazon_ads_models import AmazonAdsReport

    fake = SlowAmazon({"SP": SP})
    connect(db, monkeypatch, fake)
    first = amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None, wait_rounds=0)
    db.commit()
    asked = sum(1 for a in fake.asked if a[0] == "POST")
    assert first.problems == [] and first.rows == 0 and first.pending == 12  # UK and FR: 3 parts of 90 days each, SP and its search terms
    assert amazon_ads.profile_for(db, "UK").synced_from is None  # not loaded yet: P&L keeps its estimate
    # The collect job (no asking): Amazon still making them (twice), then ready.
    for _ in range(2):
        assert amazon_ads.sync(db, date(2026, 10, 1), asking=False, wait_rounds=0).pending == 12
    done = amazon_ads.sync(db, date(2026, 10, 1), asking=False, wait_rounds=0)
    db.commit()
    assert done.pending == 0 and done.rows == 4 and sum(1 for a in fake.asked if a[0] == "POST") == asked
    assert amazon_ads.profile_for(db, "UK").synced_from == date(2026, 7, 3)
    # Asked again soon after: no report is asked for again (made in the last 12 hours).
    amazon_ads.sync(db, date(2026, 10, 1), wait_rounds=0)
    assert db.scalar(select(func.count()).select_from(AmazonAdsReport)) == 12
    # One Amazon never makes: failed after 6 hours, and said so.
    db.add(AmazonAdsReport(profile_id=amazon_ads.profile_for(db, "UK").id, ad_product="SP", start=date(2026, 9, 1),
                           end=date(2026, 9, 30), report_id="never", batch="b", status="pending",
                           asked_at=datetime.now(UTC) - timedelta(hours=7)))
    db.commit()
    fake.checks[("/reporting/reports/never", "111")] = -100
    late = amazon_ads.sync(db, date(2026, 10, 1), asking=False, wait_rounds=0)
    assert any("within 6 hours" in p for p in late.problems)


def test_the_collect_job_is_silent_when_nothing_waits_and_collects_when_some_do(db, ads_keys, monkeypatch):
    from app.models import SyncRun
    from worker import jobs

    assert jobs.collect_amazon_ads() is True and db.scalar(select(func.count()).select_from(SyncRun)) == 0  # not connected
    fake = SlowAmazon({"SP": SP})
    connect(db, monkeypatch, fake)
    assert jobs.collect_amazon_ads() is True and db.scalar(select(func.count()).select_from(SyncRun)) == 0  # nothing waiting
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None, wait_rounds=0)
    db.commit()
    for _ in range(3):
        assert jobs.collect_amazon_ads() is True
    db.expire_all()
    assert not amazon_ads.pending_reports(db)
    runs = db.scalars(select(SyncRun).where(SyncRun.job == "collect_amazon_ads")).all()
    assert len(runs) == 3 and runs[-1].rows == 4
    history = manual_sync.history(db, "sync_amazon_ads", also={"collect_amazon_ads": "Collected automatically"})
    assert history[0].by == "Collected automatically"


def test_a_duplicate_request_uses_the_report_amazon_is_already_making(db, ads_keys, monkeypatch):
    from app.amazon_ads_models import AmazonAdsReport

    class Duplicate(FakeAmazon):
        def request(self, method, url, headers=None, **kwargs):
            if method == "POST" and url.endswith("/reporting/reports") and kwargs["json"]["configuration"]["reportTypeId"] == "sbCampaigns":
                self.asked.append((method, "/reporting/reports", headers.get("Amazon-Advertising-API-Scope")))
                return Response({"code": "425", "detail": "The Request is a duplicate of : SB"}, 425)
            return super().request(method, url, headers=headers, **kwargs)

    fake = Duplicate({"SP": SP, "SB": SB})
    connect(db, monkeypatch, fake)
    result = amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    assert result.problems == [] and result.rows == 6
    assert {r.report_id for r in db.scalars(select(AmazonAdsReport).where(AmazonAdsReport.ad_product == "SB"))} == {"SB"}


def test_dev_loaded_only_3_weeks_is_filled_back_to_5_weeks_once(db, ads_keys, monkeypatch):
    # Dev before v0.9.2 loaded 21 days; it goes back to 35 at the next sync, then 14 days a sync again.
    monkeypatch.setattr(amazon_ads, "DEV_FIRST_DAYS", 21)
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    fake = FakeAmazon({"SP": SP})
    connect(db, monkeypatch, fake)
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    assert reports_asked(db, "SP") == [(date(2026, 9, 10), date(2026, 9, 30))]
    monkeypatch.setattr(amazon_ads, "DEV_FIRST_DAYS", 35)
    a_day_later(db)
    amazon_ads.sync(db, date(2026, 10, 2), sleep=lambda s: None)
    db.commit()
    assert reports_asked(db, "SP") == [(date(2026, 8, 28), date(2026, 9, 27)), (date(2026, 9, 10), date(2026, 9, 30)),
                                       (date(2026, 9, 28), date(2026, 10, 1))]
    assert amazon_ads.profile_for(db, "UK").synced_from == date(2026, 8, 28)
    a_day_later(db)
    amazon_ads.sync(db, date(2026, 10, 3), sleep=lambda s: None)
    db.commit()
    assert (date(2026, 9, 19), date(2026, 10, 2)) in reports_asked(db, "SP") and len(reports_asked(db, "SP")) == 4  # the last 14 days


def test_production_never_refills_beyond_its_first_sync(db, ads_keys, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "prod")
    fake = FakeAmazon({"SP": SP})
    connect(db, monkeypatch, fake)
    amazon_ads.sync(db, date(2026, 10, 1), sleep=lambda s: None)
    db.commit()
    uk = amazon_ads.profile_for(db, "UK")
    uk.synced_from = date(2026, 9, 1)  # e.g. Amazon had less than 90 days
    db.commit()
    a_day_later(db)
    amazon_ads.sync(db, date(2026, 10, 2), sleep=lambda s: None)
    db.commit()
    assert (date(2026, 9, 18), date(2026, 10, 1)) in reports_asked(db, "SP")  # just the last 14 days
    assert len(reports_asked(db, "SP")) == 3 + 1  # the first sync's 3 parts, then one 14-day report: no refill


def test_lost_damaged_and_search_brand_use_the_whole_screen_width(logged_in):
    for tab in ("lost-damaged", "search-brand"):
        assert "max-w-none" in logged_in.get(f"/reports/amazon/{tab}").text
    assert "max-w-none" not in logged_in.get("/reports/amazon/returns-quality").text  # not built yet


def test_inventory_health_uses_the_whole_screen_width(logged_in):
    assert "max-w-none" in logged_in.get("/reports/amazon/inventory-health").text
