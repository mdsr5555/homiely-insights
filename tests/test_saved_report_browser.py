"""Optional real-browser check (BROWSER_TESTS=1): a saved eBay report opens laid out like the
Monthly report's table: as wide, the same columns, sub-rows under their product, read-only."""
import os

import pytest
from sqlalchemy import select

from app.ebay_models import EbaySavedReport

from .test_ebay import configured  # noqa: F401  (a fixture)
from .test_ebay_reports import MONTH, sale, shop
from .test_order_browser import browser_page  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
SHOTS = os.environ.get("HOMIELY_SCREENSHOTS")  # a folder: screenshots of both pages, to look at


def test_a_saved_report_looks_like_the_monthly_report(browser_page, logged_in, db, configured):
    a, rug = shop(logged_in, db)
    sale(db, a, "111", "RUG-GR", 3, "12.49", 7)
    logged_in.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "name": "October final"})
    record = db.scalar(select(EbaySavedReport))
    page = browser_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}")
    live_headers = page.locator("[data-monthly-report] thead th").all_inner_texts()
    live_width = page.locator("[data-report-scroll]").bounding_box()["width"]
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "live.png"), full_page=True)
    page.goto(f"http://localhost/reports/ebay/saved/{record.id}")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "saved-collapsed.png"), full_page=True)
    headers = page.locator("[data-saved-table] thead th").all_inner_texts()
    # The same columns as the Monthly report's table (its last column is the Breakdown links).
    assert [h.strip() for h in headers] == [h.strip().rstrip(" ↓↑") for h in live_headers[:-1]]
    box = page.locator("[data-saved-scroll]").bounding_box()
    assert box["width"] >= live_width - 40  # as wide as the Monthly report
    # Nothing squeezed: every figure on one line, the table no wider than its box (no sideways scroll at 1440).
    table = page.locator("[data-saved-table]").bounding_box()
    assert table["width"] <= box["width"] + 1
    for cell in page.locator("[data-saved-table] tbody tr[data-parent] td").all()[1:]:
        assert cell.evaluate("e => getComputedStyle(e).whiteSpace") == "nowrap", cell.inner_text()
        assert cell.evaluate("e => e.scrollWidth <= e.clientWidth"), cell.inner_text()  # nothing cut off
    # The price rows open under their product; nothing to type into.
    assert page.locator("[data-saved-point]:visible").count() == 0
    page.get_by_role("button", name="Expand all").click()
    assert page.locator("[data-saved-point]:visible").count() == 3
    assert page.locator("[data-saved-table] input").count() == 0
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "saved-expanded.png"), full_page=True)
