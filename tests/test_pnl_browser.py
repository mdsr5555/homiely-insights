"""Optional real-browser check (BROWSER_TESTS=1): Amazon Profit & Loss. The VAT switch changes
every figure without reloading, the table sorts by its headings, searches live, shows 50
products a page with a summary of the matching ones, and its header row and product column stay
put while it scrolls inside its own box; the cost pop-up lists the product's costs."""
import os
from datetime import timedelta

import pytest

from app.services import pnl
from app.services.sales import local_today

from .pnl_year import year_of_data
from .test_order_browser import browser_page  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
SHOTS = os.environ.get("HOMIELY_SCREENSHOTS")


def test_vat_switch_sort_search_pages_and_sticky_table(browser_page, logged_in, db):
    year_of_data(db, local_today(), skus=70, orders_per_day=40, days=40)
    pnl.clear_cache()
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 860})
    page.goto("http://localhost/reports/amazon/profit-loss?period=30d&marketplace=UK")
    rows = page.locator("[data-rows] tr[data-row]:visible")
    assert rows.count() == 50  # a page
    assert "of 70" in page.locator("[data-pager-text]").inner_text()
    revenue = page.locator('[data-sum="revenue"]').inner_text()
    kpi = page.locator('[data-kpis][data-only="incl"] [data-kpi="Revenue"]').inner_text()
    url = page.url
    # Excluding VAT: no reload, every figure changes, the address remembers it.
    page.evaluate("window.notReloaded = true")
    page.locator('[data-vat-toggle] label', has_text="Excluding VAT").click()
    assert page.evaluate("window.notReloaded") is True
    assert page.locator('[data-kpis][data-only="excl"]').is_visible() and not page.locator('[data-kpis][data-only="incl"]').is_visible()
    assert page.locator('[data-sum="revenue"]').inner_text() != revenue and "vat=excl" in page.url and page.url != url
    assert page.locator('[data-kpis][data-only="excl"] [data-kpi="Revenue"]').inner_text() != kpi
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "pnl-excl.png"), full_page=True)
    # Sort by name, both ways, from the heading.
    page.locator('[data-pnl-table] [data-sort="label"]').click()
    first = rows.first.get_attribute("data-label")
    page.locator('[data-pnl-table] [data-sort="label"]').click()
    assert rows.first.get_attribute("data-label") > first
    page.locator('[data-sort-select]').select_option("revenue-desc")
    values = [float(r.get_attribute("data-revenue-e")) for r in rows.all()[:10]]
    assert values == sorted(values, reverse=True)
    # Live search: the table and the summary follow.
    page.locator("[data-table-search]").fill("perf-007")
    assert rows.count() == 1 and page.locator('[data-sum="rows"]').inner_text() == "1"
    page.locator("[data-table-search]").fill("")
    # Its own scroll: the header row and product column stay put.
    box = page.locator("[data-report-scroll]")
    head = page.locator("[data-pnl-table] thead th").first.bounding_box()
    box.evaluate("el => { el.scrollTop = 600; el.scrollLeft = 400; }")
    after = page.locator("[data-pnl-table] thead th").first.bounding_box()
    assert abs(after["y"] - head["y"]) < 2 and abs(after["x"] - head["x"]) < 2
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # The cost pop-up: the product's costs (none landed in this data) and a box to type one.
    box.evaluate("el => { el.scrollTop = 0; el.scrollLeft = 0; }")
    rows.first.locator("[data-cost-open]").click()
    dialog = page.locator("[data-cost-dialog]")
    assert dialog.is_visible() and "No landed costs" in dialog.inner_text() and dialog.locator("[data-cost-form] input").is_visible()
    # A phone: the page itself never scrolls sideways.
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "pnl-phone.png"), full_page=True)
