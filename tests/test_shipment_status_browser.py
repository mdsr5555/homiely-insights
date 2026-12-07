"""Optional real-browser checks: status dropdowns save at once for a simple change ("Saved"),
ask first for one with side effects (cancelling the question puts the dropdown back), and the
pop-ups after creating the order's last shipment and after the freight is paid."""
import os

import pytest

from app.models import PurchaseOrder, Shipment
from app.services import dates
from app.services.sales import local_today

from .test_order_browser import browser_page  # noqa: F401 (fixture)
from .test_shipments import FBA_ID, big_order, create, fresh, legs_of, shipment_form

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")


def expect(locator):
    from playwright.sync_api import expect as playwright_expect  # only installed for browser checks
    return playwright_expect(locator)


def shot(page, name):
    if os.environ.get("SHOT"):
        page.screenshot(path=f"{os.environ['SHOT']}-{name}.png")


def test_shipment_dropdown_saves_or_asks(browser_page, logged_in, db):
    page = browser_page
    page.set_viewport_size({"width": 1100, "height": 900})
    order, orange, orange_fr = big_order(db)
    shipment_id = create(logged_in, order, {orange: 40}, destination="private_uk")
    page.goto(f"http://localhost/shipments/{shipment_id}")
    status = page.locator("#shipment-status")

    # Booked → In transit: saved at once.
    status.select_option("in_transit")
    page.locator("[data-shipment-status] [data-saved]").wait_for()
    assert legs_of(db, shipment_id)[0].status == "in_transit"
    shot(page, "saved")

    # Back to Booked (super admin): asks first; Cancel puts it back, nothing changes.
    status.select_option("booked")
    confirm = page.locator("#status-confirm")
    confirm.wait_for()
    assert "Move" in confirm.inner_text() and "back to Booked" in confirm.inner_text()
    shot(page, "confirm")
    confirm.get_by_role("button", name="Cancel", exact=True).click()
    expect(status).to_have_value("in_transit")
    assert legs_of(db, shipment_id)[0].status == "in_transit"

    # Received: its received-units form; Escape puts the dropdown back.
    status.select_option("received")
    dialog = page.locator("#receive-shipment")
    dialog.wait_for()
    shot(page, "receive")
    page.keyboard.press("Escape")
    expect(status).to_have_value("in_transit")

    # Received for real, then back to In transit with the confirmation: the receipt is reversed.
    status.select_option("received")
    dialog.get_by_role("button", name="Mark received").click()
    page.get_by_text("Private UK received.").first.wait_for()  # Storage is disconnected: no "added to storage"
    assert legs_of(db, shipment_id)[0].status == "received"
    page.locator("#shipment-status").select_option("in_transit")
    page.locator("#status-confirm").get_by_text("Its receipt is reversed").wait_for()
    page.locator("#status-confirm").get_by_role("button", name="Move back").click()
    page.locator("[data-receipt-reversed]").wait_for()
    assert legs_of(db, shipment_id)[0].status == "in_transit"


def test_order_dropdown_asks_before_cancelling(browser_page, logged_in, db):
    page = browser_page
    order, orange, orange_fr = big_order(db)
    page.goto(f"http://localhost/orders/{order.id}")
    status = page.locator("#order-status")
    status.select_option("cancelled")
    confirm = page.locator("#status-confirm")
    confirm.wait_for()
    assert f"Cancel {order.po_number}?" in confirm.inner_text()
    confirm.get_by_role("button", name="Cancel", exact=True).click()
    expect(status).to_have_value("ready_for_shipment")
    assert fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment"


def test_complete_and_in_transit_pop_ups(browser_page, logged_in, db):
    page = browser_page
    page.set_viewport_size({"width": 1100, "height": 900})
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    today = dates.fmt(local_today())
    # The last units, with the freight paid: both pop-ups, one after the other.
    response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 40}, destination="private_uk",
                                                                  freight_paid="yes", freight_paid_on=today), follow_redirects=False)
    shipment_id = int(response.headers["location"].rsplit("/", 1)[1])
    page.goto(f"http://localhost/shipments/{shipment_id}")
    complete = page.locator("#complete-prompt")
    complete.wait_for()
    # The freight was paid with it: the question is worded for the freight.
    assert f"Freight is paid for {fresh(db, Shipment, shipment_id).shipment_number}. Mark {order.po_number} as Completed?" in complete.inner_text()
    shot(page, "complete")
    complete.get_by_role("button", name="Not now").click()
    transit = page.locator("#transit-prompt")
    transit.wait_for()
    assert "Change status from Booked to In transit?" in transit.inner_text()
    shot(page, "transit")
    transit.get_by_role("button", name="Yes, in transit").click()
    page.locator("[data-shipment-status] [data-saved]").wait_for()
    assert legs_of(db, shipment_id)[0].status == "in_transit"
    assert fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment"


def test_complete_pop_up_needs_the_balance_paid_date(browser_page, logged_in, db):
    page = browser_page
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    shipment_id = create(logged_in, order, {orange: 40}, destination="private_uk")
    page.goto(f"http://localhost/shipments/{shipment_id}")
    complete = page.locator("#complete-prompt")
    complete.wait_for()
    date = complete.locator("[data-balance-paid]")
    assert date.get_attribute("required") is not None and complete.locator("[data-date-open]").count() == 1
    complete.get_by_role("button", name="Mark completed").click()  # empty: the browser stops it
    assert complete.is_visible() and fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment"
    date.fill(dates.fmt(local_today()))
    complete.get_by_role("button", name="Mark completed").click()
    page.get_by_text(f"{order.po_number} is completed.").wait_for()
    order = fresh(db, PurchaseOrder, order.id)
    assert order.status == "completed" and order.balance_paid_date == local_today()
