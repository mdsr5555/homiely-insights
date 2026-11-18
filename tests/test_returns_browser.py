"""Optional real-browser check (BROWSER_TESTS=1): the eBay returns list's search filters the rows as
you type, at once (no request to the server), and the count follows."""
import os
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.services import ebay_returns
from app.services.sales import local_today

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_ebay_returns import member
from .test_order_browser import browser_page  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")


def test_the_returns_search_filters_as_you_type(browser_page, db, configured):
    a = account(db)
    cover(a)
    recent = datetime.combine(local_today(), datetime.min.time(), tzinfo=UTC) + timedelta(hours=1)
    reasons = ["NOT_AS_DESCRIBED", "ARRIVED_DAMAGED", "NO_LONGER_NEED_ITEM"]
    for n in range(300):  # plenty of rows: the search must stay instant
        ebay_returns.store(db, a, member(f"R{n:03}", f"O-{n:03}", f"9{n:03}", opened=recent, reason=reasons[n % 3]))
    db.commit()
    page = browser_page
    page.set_viewport_size({"width": 1440, "height": 900})
    requests = []
    page.goto("http://localhost/returns?tab=ebay")
    page.on("request", lambda request: requests.append(request.url))
    box = page.locator("[data-returns-search]")
    started = time.monotonic()
    box.press_sequentially("damag", delay=20)
    page.wait_for_function("document.querySelectorAll('[data-ebay-return]:not([hidden])').length === 100")
    assert time.monotonic() - started < 3
    page.locator("#ebay-returns-list").scroll_into_view_if_needed()
    page.evaluate("window.scrollTo(0, 0)")
    if os.environ.get("HOMIELY_SCREENSHOTS"):
        page.screenshot(path=os.path.join(os.environ["HOMIELY_SCREENSHOTS"], "returns-search.png"))
    assert page.locator("[data-returns-count]").inner_text() == "(100 of 300)"
    box.fill("o-007")
    page.wait_for_function("document.querySelectorAll('[data-ebay-return]:not([hidden])').length === 1")
    box.fill("nothing like it")
    page.wait_for_function("!document.querySelector('[data-returns-none]').hidden")
    box.fill("")
    page.wait_for_function("document.querySelectorAll('[data-ebay-return]:not([hidden])').length === 300")
    assert not any("/returns" in url for url in requests)  # no request to the server while typing
    # By product and Reasons side by side.
    left, right = page.locator("#ebay-by-product").bounding_box(), page.locator("#ebay-reasons").bounding_box()
    assert left["y"] == right["y"] and left["x"] < right["x"]
