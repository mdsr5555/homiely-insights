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


@pytest.mark.parametrize("width", [1366, 390])
def test_the_ebay_inbox_fits_the_screen(browser_page, logged_in, db, width):
    from datetime import UTC, date, datetime

    from app.support.models import SupportProposal, SupportThread

    for n, status in enumerate(("proposed", "proposed", "with_buyer")):
        t = SupportThread(channel="ebay", source="case" if n == 1 else "inquiry", source_ref=f"INR-53905309{n}", status=status,
                          ebay_status="WAITING_SELLER_RESPONSE" if status == "proposed" else "WAITING_BUYER_RESPONSE",
                          order_ref=f"07-15326-9804{n}", sku="RUG-FF-WH-L", tracking_number="C00HHA0123456789", carrier="evri",
                          shipped_on=date(2026, 11, 10), title="Floor Protection Large Faux Fur Sheepskin Rug 60*110cm Mats Soft Fluffy Shaggy",
                          opened_at=datetime(2026, 11, 15, 8, 51, tzinfo=UTC))
        db.add(t)
        db.flush()
        db.add(SupportProposal(thread_id=t.id, case_type="inr_unknown", confidence="medium", action="check_tracking", model="claude-opus-5-5",
                               summary="Not received after 3 weeks; Evri tracking to check before replying.",
                               action_detail="Open the Evri link and check the last scan.", needs_human=n == 1,
                               human_reason="Escalated to eBay." if n == 1 else None,
                               draft_reply="Hello, I'm sorry your rug hasn't arrived. We're checking with Evri and will update you within 24 hours.\n\nKind regards, Homiely"))
    db.commit()
    page = browser_page
    page.set_viewport_size({"width": width, "height": 800})
    page.goto("http://localhost/support/ebay")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, f"support-ebay-inbox-{width}.png"), full_page=True)
    wide = page.evaluate("""[...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > window.innerWidth + 1)
        .slice(0, 5).map(e => e.tagName + '.' + (e.className || '').toString().slice(0, 80) + ' ' + Math.round(e.getBoundingClientRect().right))""")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (width, wide)
