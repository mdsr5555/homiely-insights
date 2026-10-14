"""Completing an order only when every unit is shipped and received (or with a shortfall),
date pickers and live checks, the order lines by stage, units hints and the production
form's line layout (PLAN.md sections 6 and 9)."""
from html import unescape

from app.models import PurchaseOrder
from app.services.completion import completion_problems, describe, shortfall_by_sku
from app.services.orders import production_units
from app.services.shipments import transit_units

from .test_orders import add_supplier, make_order, start_order
from .test_shipments import big_order, create, receive
from .test_super_admin_ddp import ddp_order, receive_delivery
from .test_web import seed


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def problems(order):
    return [p.text for p in completion_problems(order)]


# ---------------------------------------------------------------- completing


def test_an_order_completes_only_when_every_unit_is_shipped_and_received(logged_in, db):
    order, orange, orange_fr = big_order(db)  # 100 × BPB-2P-O, 40 × BPB-2P-O - Fr, ready for shipment
    uk = create(logged_in, order, {orange: 60})
    assert problems(fresh(db, order.id)) == [
        "BPB-2P-O: 40 units not on any shipment",
        "BPB-2P-O - Fr: 40 units not on any shipment",
        "SH-2026-001 → Amazon UK not yet received",
    ]
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert 'id="completion-problems"' not in page
    assert f'href="/shipments/new?order_id={order.id}"' in page
    assert "disabled data-keep-disabled" not in page
    assert "Complete with shortfall" in page  # super admin

    page = unescape(logged_in.post(f"/orders/{order.id}/complete").text)
    assert 'id="completion-problems"' in page
    assert "PO-2026-001 can't be completed yet: BPB-2P-O: 40 units not on any shipment;" in page
    assert fresh(db, order.id).status == "ready_for_shipment"
    # Change status to Completed follows the same rule.
    logged_in.post(f"/orders/{order.id}/status", data={"status": "completed"})
    assert fresh(db, order.id).status == "ready_for_shipment"

    private = create(logged_in, order, {orange: 40, orange_fr: 40}, destination="private_uk")
    assert problems(fresh(db, order.id)) == ["SH-2026-001 → Amazon UK not yet received", "SH-2026-002 → Private UK not yet received"]
    receive(logged_in, db, uk, [60])
    receive(logged_in, db, private, [40, 39])  # short by one, but received: that's fine
    assert problems(fresh(db, order.id)) == []
    page = logged_in.get(f"/orders/{order.id}").text
    assert 'id="completion-problems"' not in page and "Complete with shortfall" not in page
    logged_in.post(f"/orders/{order.id}/complete")
    assert fresh(db, order.id).status == "completed"


def test_ddp_orders_complete_when_every_unit_is_on_a_received_destination(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "06/10/2026", "ddp_eta": "20/11/2026"})
    assert problems(fresh(db, order.id)) == [
        "BPB-2P-O - Fr: 30 units not on any delivery destination",
        "Amazon UK delivery not yet received",
        "Private UK delivery not yet received",
    ]
    receive_delivery(logged_in, order, fresh(db, order.id).ddp_destinations[1], [40, 10])
    assert problems(fresh(db, order.id))[1:] == ["Amazon UK delivery not yet received"]


def test_complete_with_shortfall(logged_in, as_admin, as_manager, db):
    order, orange, orange_fr = big_order(db)
    uk = create(logged_in, order, {orange: 60})
    order = fresh(db, order.id)
    assert shortfall_by_sku(order) == [
        {"sku": "BPB-2P-O", "not_shipped": 40, "not_received": 60},
        {"sku": "BPB-2P-O - Fr", "not_shipped": 40, "not_received": 0},
    ]
    assert describe(shortfall_by_sku(order), False) == "BPB-2P-O: 40 not shipped, 60 not received; BPB-2P-O - Fr: 40 not shipped"
    assert transit_units(db, [orange.id])[orange.id] == 0  # an Amazon leg: Amazon's Inbound, never Transit
    assert production_units(db, [orange.id])[orange.id] == 40

    url = f"/orders/{order.id}/complete-shortfall"
    assert as_manager.post(url, data={"reason": "Supplier short-shipped"}).status_code == 403
    page = unescape(as_admin.post(url, data={"reason": "short"}).text)
    assert "Write why it's short (at least 10 characters)" in page and fresh(db, order.id).status == "ready_for_shipment"

    page = unescape(as_admin.post(url, data={"reason": "Supplier short-shipped 80 units"}).text)
    assert "is completed with a shortfall (BPB-2P-O: 40 not shipped, 60 not received; BPB-2P-O - Fr: 40 not shipped)" in page
    order = fresh(db, order.id)
    assert order.status == "completed" and order.shortfall_reason == "Supplier short-shipped 80 units"
    assert order.shortfall_items[0] == {"sku": "BPB-2P-O", "not_shipped": 40, "not_received": 60}
    assert any(a.message.startswith("Completed with shortfall (BPB-2P-O: 40 not shipped") and "Reason: Supplier short-shipped 80 units" in a.message
               for a in order.activity)
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert 'id="shortfall"' in page and "Completed with a shortfall" in page and "Reason: Supplier short-shipped 80 units" in page
    # The missing units count nowhere any more.
    assert transit_units(db, [orange.id])[orange.id] == 0 and production_units(db, [orange.id])[orange.id] == 0
    assert "SH-2026-001" not in logged_in.get(f"/skus/{orange.id}").text.split('id="on-the-way"')[1].split("</section>")[0]
    assert uk


def test_override_still_completes_for_testing(logged_in, db):
    order, *_ = big_order(db)
    logged_in.post(f"/orders/{order.id}/status", data={"status": "completed", "override": "1",
                                                       "justification": "Testing the completed screens"})
    order = fresh(db, order.id)
    assert order.status == "completed" and order.is_test


# ---------------------------------------------------------------- order lines by stage


def grid(page):
    return page.split("data-line-grid")[1].split("</dl>")[0]


def test_order_lines_show_columns_by_stage(logged_in, db):
    orange, *_ = seed(db)
    finding = start_order(logged_in, db, [(orange, 100)], line_target=["2.75"])
    cells = grid(logged_in.get(f"/orders/{finding.id}").text)
    assert "Units" in cells and "Target unit price" in cells and "$2.75" in cells
    assert "Unit price<" not in cells and "Line total" not in cells and "Shipped" not in cells

    production = make_order(db, add_supplier(db), orange, 100)
    cells = grid(logged_in.get(f"/orders/{production.id}").text)
    assert "Unit price<" in cells and "Line total" in cells and "Shipped" not in cells and "Remaining" not in cells

    ready = make_order(db, production.supplier, orange, 100, status="ready_for_shipment")
    cells = grid(logged_in.get(f"/orders/{ready.id}").text)
    assert "Unit price<" in cells and "Shipped" in cells and "Remaining" in cells


# ---------------------------------------------------------------- dates: picker and live checks


def test_every_date_field_has_a_picker_and_no_hint_lines(logged_in, db):
    assert logged_in.get("/static/vendor/flatpickr/flatpickr.min.js").status_code == 200
    assert logged_in.get("/static/vendor/flatpickr/flatpickr.min.css").status_code == 200
    orange, *_ = seed(db)
    html = logged_in.get("/orders/new").text
    assert "flatpickr.min.js" in html and 'dateFormat: "d/m/Y"' in html and "firstDayOfWeek: 1" in html
    assert "allowInput: true" in html and "data-date-open" in html
    assert "Target unit prices (USD) are per line" not in html
    order = start_order(logged_in, db, [(orange, 10)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    for hint in ("DD/MM/YYYY</span>", "Not before the order date", "When the supplier says"):
        assert hint not in html, hint
    assert html.count("data-date-open tabindex") == 3  # order, deposit and balance dates; ready is calculated


def test_date_rules_are_checked_live(logged_in, db):
    shipment_order, orange, _ = big_order(db)  # sets up the SKUs too
    order = start_order(logged_in, db, [(orange, 10)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    # A red message under the field and the save button off while a rule is broken.
    assert "window.homielyCheck" in html and "data-live-error" in html and "Fix the fields marked in red first." in html
    assert 'id="ready-preview"' in html and "function showReady()" in html
    assert "The balance paid date can't be before the order date or the deposit paid date." in html
    html = logged_in.get("/shipments/new", params={"order_id": shipment_order.id}).text
    assert "when the order was marked ready for shipment" in html  # dispatch vs ready date
    assert "The ETA can't be before the dispatch date." in html  # each leg
    assert "not yet allocated to a destination." in html and "units not packed" in html  # cartons and units


def test_units_hints_on_shipment_legs(logged_in, db):
    order, *_ = big_order(db)
    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    # Each content row: "15 of 37 left" for its carton type, across every destination.
    assert "data-content-left" in html and '" of "' in html and '" left"' in html


def test_units_hints_on_ddp_destinations(logged_in, db):
    ddp, *_ = ddp_order(logged_in, db)
    html = logged_in.get(f"/orders/{ddp.id}/edit").text
    assert "data-units-hint" in html and '" total"' in html and '" remaining"' in html


def test_production_form_lines_line_up(logged_in, db):
    orange, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 10)], line_target=["5"])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    line = html.split("data-line>")[1].split("<details")[0]
    # Every column: a one-line label over a 40px control; the target hint is placed in space
    # kept under the row, so it can't push the price box out of line.
    assert "items-start pb-4" in line and line.count("block h-4 leading-4") == 4
    assert 'absolute left-0 top-full' in line and "Target $5" in line
