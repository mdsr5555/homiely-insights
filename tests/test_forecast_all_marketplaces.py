"""The forecast (and days left, run-out date, suggested order and status) uses every marketplace
combined per master product: Amazon UK, Amazon France and eBay; the Breakdown shows the split.
Status: Order now at 10 days or fewer, Order soon up to 60, Healthy over 60 (Stock cards and
Overview alike)."""
import re
from datetime import timedelta

import pytest

from app.models import DailySales, Sku
from app.services.sales import local_today, sku_statuses

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_overview_ebay import linked_listing, sell
from .test_simple_catalogue import link, product
from .test_web import snapshot


def daily(db, sku, market, per_day, days=60):
    today = local_today()
    for n in range(1, days + 1):
        db.add(DailySales(sku_id=sku.id, marketplace=market, date=today - timedelta(days=n), units=per_day, orders=per_day,
                          revenue=0, currency="GBP" if market == "UK" else "EUR"))
    db.commit()


def amazon_sku(db, code, p, market, stock):
    sku = Sku(seller_sku=code, asin=f"B0{code[-6:]}", fnsku=f"X0{code[-6:]}", listing_status="active", show_in_overview=True)
    db.add(sku)
    db.flush()
    db.add(snapshot(sku, market, fulfillable=stock))
    db.commit()
    link(db, sku, p, region=market)
    db.refresh(sku)
    return sku


@pytest.fixture
def basket(db, configured, monkeypatch):
    """2 a day on Amazon UK, 1 on Amazon France and 1 on eBay for 60 days: 4 a day together.
    Stock: 300 at Amazon UK and 100 at Amazon France, so 100 days left."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "sales_marketplaces", "UK,FR")  # the default outside the tests
    p = product(db, "BASKET", name="Bread basket")
    uk = amazon_sku(db, "FBA-BASKET-UK", p, "UK", 300)
    fr = amazon_sku(db, "FBA-BASKET-FR", p, "FR", 100)
    daily(db, uk, "UK", 2)
    daily(db, fr, "FR", 1)
    a = account(db)
    cover(a)
    linked_listing(db, a, "777", "BASKET-EBAY", p)
    for n in range(1, 61):
        sell(db, a, "777", "BASKET-EBAY", 1, n, n)
    db.commit()
    return p, uk, fr


def card(html, code):
    return html.split(f'data-stock-card="{code}"')[1].split("data-stock-card=")[0]


def test_the_forecast_combines_amazon_uk_amazon_france_and_ebay(logged_in, db, basket):
    p, uk, fr = basket
    html = card(logged_in.get("/stock").text, "BASKET")
    # 4 a day x 90 days (Amazon UK alone would say 180).
    assert re.search(r'text-lg font-semibold tabular-nums">360<', html)
    # The split is behind the forecast's (i), not on the card.
    panel = html.split("data-forecast-split>")[1].split("</span>")[0]
    assert panel == "Last 180 days: Amazon UK 120 · Amazon France 60 · eBay 60"
    assert html.index("data-forecast-split") < html.index("units expected to sell")  # inside the (i), not on the card
    # Days left = (300 + 100 Amazon stock) / 4 a day = 100: Healthy, the same for each of its SKUs.
    statuses = sku_statuses(db, [uk, fr], local_today())
    for status, rate in statuses.values():
        assert rate.per_day == pytest.approx(4)
        assert status.days_left == pytest.approx(100) and status.colour == "green" and status.label == "Healthy"
        assert status.run_out == local_today() + timedelta(days=100)
        assert status.suggested_order == 4 * (60 + 90) - 400


def test_the_sku_page_breakdown_splits_the_forecast_by_marketplace(logged_in, db, basket):
    _, uk, _ = basket
    html = logged_in.get(f"/skus/{uk.id}/forecast", params={"days": 30}).text
    assert ">120</span>" in html  # 4 a day x 30 days, for the whole product
    assert "based on all marketplaces: Amazon UK, Amazon France and eBay" in html
    breakdown = html.split("data-forecast-breakdown")[1]
    rows = dict(re.findall(r'data-split="([^"]+)"><td class="py-1">[^<]+</td><td class="py-1 text-right">(\d+)</td>', breakdown))
    assert rows == {"Amazon UK": "60", "Amazon France": "30", "eBay": "30"}  # the last 30 days
    assert ">50%<" in breakdown and ">25%<" in breakdown  # shares of the last 180 days
    assert "covers the next 30 days" in html  # 400 units at 4 a day


def test_the_explanations_say_all_marketplaces(logged_in, db, basket):
    _, uk, _ = basket
    page = logged_in.get(f"/skus/{uk.id}").text
    assert "based on <em>all marketplaces</em>" in page and "<em>Healthy</em> (green) over 60 days" in page
    assert "based on <em>all marketplaces</em>" in logged_in.get("/help").text
    assert "Based on all marketplaces (Amazon UK, Amazon France and eBay) combined" in logged_in.get("/stock").text


@pytest.mark.parametrize("stock, colour, label", [
    (40, "red", "Order now"),      # 10 days at 4 a day
    (44, "orange", "Order soon"),  # 11 days
    (240, "orange", "Order soon"),  # exactly 60
    (244, "green", "Healthy"),     # 61
])
def test_overview_and_stock_cards_use_the_10_and_60_day_thresholds(logged_in, db, basket, stock, colour, label):
    from app.models import InventorySnapshot

    _, uk, fr = basket
    for snap in db.query(InventorySnapshot).all():
        snap.fulfillable = stock if snap.sku_id == uk.id else 0
    db.commit()
    overview = logged_in.get("/").text
    action = overview.split('id="action-stock"')[1].split('id="action-amazon"')[0]
    assert ("FBA-BASKET-UK" in action) == (colour != "green")  # Action needed: Order now and Order soon
    assert (f'aria-label="{label}"' in action) == (colour != "green")
    assert ">Healthy</span>" in overview
    assert re.findall(r'data-stock-card="([^"]+)"', logged_in.get("/stock", params={"status": colour}).text) == ["BASKET"]
    assert f'aria-label="{label}"' in card(logged_in.get("/stock").text, "BASKET")


def test_the_thresholds_are_settings(logged_in, db, basket, monkeypatch):
    from app.config import get_settings

    _, uk, _ = basket
    monkeypatch.setattr(get_settings(), "order_soon_days", 120)  # 100 days left is now Order soon
    status, _ = sku_statuses(db, [uk], local_today())[uk.id]
    assert status.colour == "orange"
    monkeypatch.setattr(get_settings(), "order_now_days", 100)
    assert sku_statuses(db, [uk], local_today())[uk.id][0].colour == "red"
