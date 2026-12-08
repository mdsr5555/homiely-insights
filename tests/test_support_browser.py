"""Optional real-browser check (BROWSER_TESTS=1): Support → Carrier claims and a claim's page fit
a laptop screen (1366 px) and a phone (390 px) without scrolling sideways."""
import os

import pytest

from .test_order_browser import browser_page  # noqa: F401  (a fixture)
from .test_support_claims import claim_form

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
SHOTS = os.environ.get("HOMIELY_SCREENSHOTS")


@pytest.mark.parametrize("width", [1366, 390])
def test_claims_pages_fit_the_screen(browser_page, logged_in, db, width):
    for n in range(3):
        logged_in.post("/support/claims/new", data=claim_form(tracking_number=f"C00HHA00000000{n}", follow_up_on="01/12/2026" if n == 1 else ""),
                       follow_redirects=False)
    page = browser_page
    page.set_viewport_size({"width": width, "height": 800})
    for path, name in (("/support/claims", "claims"), ("/support/claims/1", "claim"), ("/support/claims/new", "claim-form"),
                       ("/support/ebay", "ebay")):
        page.goto(f"http://localhost{path}")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (path, width)
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, f"support-{name}-{width}.png"), full_page=True)
