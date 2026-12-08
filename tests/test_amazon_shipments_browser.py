"""Optional real-browser check (BROWSER_TESTS=1): Shipments → Amazon shipments fits a laptop
screen (1366 px) without scrolling sideways."""
import os

import pytest

from .test_amazon_shipments import shipment
from .test_order_browser import browser_page  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
SHOTS = os.environ.get("HOMIELY_SCREENSHOTS")


def test_the_table_fits_a_laptop_screen(browser_page, logged_in, db):
    from datetime import date
    for n in range(6):
        row = shipment(db, f"FBA1000000{n:02d}", name=f"Bread baskets restock {n} (05/12)", tracking="1Z999AA10123456784\n1Z999AA10123456785",
                       skus=("BPB-2P-O", "BPB-4P-OO"), window_end=date(2026, 12, 17))
        row.window_start, row.ship_from_country, row.carrier, row.fc_code = date(2026, 12, 10), "CN" if n % 2 else "GB", "UPS", "BHX4"
    db.commit()
    page = browser_page
    page.set_viewport_size({"width": 1366, "height": 800})
    page.goto("http://localhost/shipments/amazon")
    box = page.locator("[data-amazon-shipments-scroll]")
    assert box.evaluate("el => el.scrollWidth <= el.clientWidth + 1")  # no sideways scroll
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "amazon-shipments-1366.png"), full_page=True)
