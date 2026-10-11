"""Optional real-browser checks for Reports (BROWSER_TESTS=1; see test_order_browser.py)."""
import os

import pytest

from .test_order_browser import browser_page  # noqa: F401
from .test_reports import shop  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
SHOTS = os.environ.get("SHOTS")


def test_navigation_and_profit_and_loss_on_phone_and_desktop(browser_page, db, shop):  # noqa: F811
    page = browser_page
    for width in (360, 768, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto("http://localhost/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026&vat=incl")
        page.wait_for_timeout(300)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
        assert page.locator("[data-kpis] > div").count() == 10
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/pnl-{width}.png", full_page=True)
    # Reports dropdown: Amazon, eBay, TikTok Shop.
    page.set_viewport_size({"width": 1280, "height": 900})
    page.locator("[data-reports-menu] summary").click()
    links = page.locator("[data-reports-menu] a").all_inner_texts()
    assert links == ["Amazon reports", "eBay reports", "TikTok Shop reports"]
    # Sorting the table and searching it.
    page.locator("[data-sort='2']").click()
    page.locator("[data-table-search]").fill("round")
    assert page.locator("tr[data-row]:visible").count() == 1
    # The custom dates show only for a custom period.
    page.locator("[data-period]").select_option("30d")
    assert page.locator("[data-custom]").is_hidden()
