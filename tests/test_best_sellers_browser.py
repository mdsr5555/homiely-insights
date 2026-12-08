"""Optional real-browser check (BROWSER_TESTS=1): the Overview's best sellers, Amazon UK, Amazon
France and eBay, in one card: three columns side by side on a wide screen, stacked on a phone."""
import os
from datetime import timedelta
from decimal import Decimal

import pytest

from app.models import DailySales, Sku
from app.services.sales import local_today

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_order_browser import browser_page  # noqa: F401  (a fixture)
from .test_overview_ebay import linked_listing, sell
from .test_simple_catalogue import product
from .test_web import _overview_seed

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
SHOTS = os.environ.get("HOMIELY_SCREENSHOTS")


def rows_inside_their_columns(page):
    """Every best seller row (and its units) stays inside its own column: long names are cut with …"""
    for key in ("amazon", "amazon_fr", "ebay"):
        column = page.locator(f'[data-best="{key}"]').bounding_box()
        for row in page.locator(f'[data-best="{key}"] [data-best-item]').all():
            box = row.bounding_box()
            assert box["x"] >= column["x"] - 1 and box["x"] + box["width"] <= column["x"] + column["width"] + 1, key
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")  # no sideways scrolling


def test_three_columns_wide_stacked_on_a_phone(browser_page, logged_in, db, configured, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "sales_marketplaces", "UK,FR")  # Amazon France sales synced
    _overview_seed(db)
    for n, units in enumerate([12, 30, 7, 19, 3]):
        sku = Sku(seller_sku=f"FBA-FRF-BLK-0{n}-FR", asin=f"B0FR00000{n}", title=f"Homiely Repose-pieds Ergonomique Hauteur Réglable 16cm, Antidérapant {n}, avec Maille Respirante, "
                  "Convient pour Bureau, Voyages et Confort à la Maison")  # long names must not spill out
        db.add(sku)
        db.flush()
        db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace="FR", date=local_today() - timedelta(days=3), units=units,
                          orders=units, revenue=Decimal("0"), currency="EUR"))
    a = account(db)
    cover(a)
    for n, units in enumerate([14, 6, 22, 9, 4]):
        p = product(db, f"RUG-FF-GR-{n}")
        linked_listing(db, a, f"9{n}", f"RUG-FF-GR-{n}", p)
        sell(db, a, f"9{n}", f"RUG-FF-GR-{n}", units, 3, 1)
    db.commit()
    page = browser_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("http://localhost/")
    card = page.locator("[data-best-sellers]")
    card.scroll_into_view_if_needed()
    columns = [page.locator(f'[data-best="{key}"]').bounding_box() for key in ("amazon", "amazon_fr", "ebay")]
    assert columns[0]["y"] == columns[1]["y"] == columns[2]["y"]  # side by side
    assert columns[0]["x"] < columns[1]["x"] < columns[2]["x"]
    assert abs(columns[0]["width"] - columns[2]["width"]) < 4  # equal columns
    assert page.locator('[data-best="amazon_fr"] [data-best-item]').count() == 5
    rows_inside_their_columns(page)
    if SHOTS:
        card.screenshot(path=os.path.join(SHOTS, "best-wide.png"))
    page.set_viewport_size({"width": 390, "height": 900})
    columns = [page.locator(f'[data-best="{key}"]').bounding_box() for key in ("amazon", "amazon_fr", "ebay")]
    assert columns[0]["y"] < columns[1]["y"] < columns[2]["y"]  # stacked
    card_box = page.locator("[data-best-sellers]").bounding_box()
    assert card_box["x"] >= 0 and card_box["x"] + card_box["width"] <= 390  # the card fits the phone
    rows_inside_their_columns(page)
    if SHOTS:
        page.locator("[data-best-sellers]").screenshot(path=os.path.join(SHOTS, "best-phone.png"))
