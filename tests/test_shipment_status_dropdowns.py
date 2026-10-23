"""Shipment and order status dropdowns: super admins in any direction (back from Received reverses
the receipt: storage with reversing entries, the units in Transit again, the order's status kept
and noted), everyone else forwards only; the pop-up to complete the order once its last units
are on shipments (with the balance paid date when missing); and the In transit pop-up once the
freight is paid."""
from html import unescape

from sqlalchemy import select

from app.models import Activity, PurchaseOrder, Shipment, StorageMovement
from app.services import dates
from app.services.sales import local_today
from app.services.shipments import storage_units, transit_units

from .test_shipments import FBA_ID, big_order, create, fresh, legs_of, receive, set_leg, shipment_form
from .test_web import tick


def messages(db, shipment_id):
    db.expire_all()
    return [a.message for a in db.scalars(select(Activity).where(Activity.shipment_id == shipment_id).order_by(Activity.id))]


def test_super_admin_moves_back_from_received_and_the_receipt_is_reversed(logged_in, db, storage_on):
    order, orange, orange_fr = big_order(db)
    tick(db, orange)
    create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    receive(logged_in, db, private, [40])
    logged_in.post(f"/orders/{order.id}/complete")
    assert fresh(db, PurchaseOrder, order.id).status == "completed"
    assert storage_units(db, [orange.id]) == {orange.id: 40} and transit_units(db, [orange.id]) == {orange.id: 0}

    page = logged_in.get(f"/shipments/{private}").text
    # Its dropdown offers every status; moving back asks first, and says the receipt is reversed.
    assert 'data-confirm-title="Move' in page and "Its receipt is reversed" in page

    response = logged_in.post(f"/shipments/{private}/status", data={"status": "in_transit"})
    assert response.status_code == 200
    leg = legs_of(db, private)[0]
    assert leg.status == "in_transit" and leg.received_at is None and leg.receipt_reversed_at is not None
    assert [line.received_units for line in leg.lines] == [None]
    assert fresh(db, Shipment, private).status == "in_transit"
    # Storage: the receipt stays in the ledger, with a reversing entry; the units are in Transit again.
    movements = db.scalars(select(StorageMovement).order_by(StorageMovement.id)).all()
    assert [(m.type, m.quantity, m.shipment_id) for m in movements] == [("received", 40, private), ("adjust", -40, private)]
    assert storage_units(db, [orange.id]) == {orange.id: 0} and transit_units(db, [orange.id]) == {orange.id: 40}
    # The order stays Completed, with a note; the log says who, old → new and "reversed receipt".
    assert fresh(db, PurchaseOrder, order.id).status == "completed"
    log = messages(db, private)
    shipment = fresh(db, Shipment, private)
    assert (f"{shipment.shipment_number} Private UK: Received → In transit (reversed receipt: 40 units taken back out of "
            f"storage, in Transit again); {order.po_number} stays Completed") in log
    entry = db.scalar(select(Activity).where(Activity.message.contains("reversed receipt")))
    assert entry.user_name == "Olivia Owner" and entry.created_at is not None
    order_page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "data-receipt-reversed" in order_page and "A receipt was reversed." in order_page and "it's still Completed" in order_page
    assert "Saved" in response.text  # next to the dropdown

    # Received again: the note goes, storage is back.
    receive(logged_in, db, private, [40])
    assert legs_of(db, private)[0].receipt_reversed_at is None
    assert storage_units(db, [orange.id]) == {orange.id: 40} and transit_units(db, [orange.id]) == {orange.id: 0}
    assert "data-receipt-reversed" not in logged_in.get(f"/orders/{order.id}").text


def test_others_are_forwards_only(logged_in, as_manager, as_admin, db, storage_on):
    order, orange, orange_fr = big_order(db)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    assert as_manager.post(f"/shipments/{private}/status", data={"status": "in_transit"}).status_code == 200
    assert legs_of(db, private)[0].status == "in_transit"
    page = as_manager.get(f"/shipments/{private}").text
    status_select = page.split('id="shipment-status"')[1].split("</select>")[0]
    assert ">Booked<" not in status_select and ">Delivered<" in status_select and 'data-dialog="receive-shipment"' in status_select

    back = as_manager.post(f"/shipments/{private}/status", data={"status": "booked"})
    assert "Only super admins can move a status back." in unescape(back.text)
    back = as_manager.post(f"/shipments/{private}/legs/{legs_of(db, private)[0].id}/status", data={"status": "booked"})
    assert "Only super admins can move a status back." in unescape(back.text)
    assert legs_of(db, private)[0].status == "in_transit"

    receive(as_manager, db, private, [40])
    set_leg(as_manager, db, private, "delivered")
    assert legs_of(db, private)[0].status == "received"
    assert storage_units(db, [orange.id]) == {orange.id: 40}
    # Admins can cancel, but not a shipment with a received destination; nor reopen one.
    refused = as_admin.post(f"/shipments/{private}/status", data={"status": "cancelled"})
    assert "can't be cancelled" in unescape(refused.text) and fresh(db, Shipment, private).status == "received"
    assert 'id="shipment-status"' not in as_admin.get(f"/shipments/{private}").text  # nothing to choose: just the badge

    # A super admin can: the receipt is reversed first (logged), then it's cancelled.
    logged_in.post(f"/shipments/{private}/status", data={"status": "cancelled"})
    assert fresh(db, Shipment, private).status == "cancelled" and storage_units(db, [orange.id]) == {orange.id: 0}
    log = messages(db, private)
    assert any("Received → Delivered (reversed receipt" in m for m in log) and any(m.endswith("→ Cancelled") for m in log)
    # ... and reopen it (its units are still free on the order).
    logged_in.post(f"/shipments/{private}/status", data={"status": "booked"})
    assert fresh(db, Shipment, private).status == "booked"
    assert any("Cancelled → " in m and "(reopened)" in m for m in messages(db, private))


def test_the_shipment_dropdown_receives_every_destination(logged_in, db, storage_on):
    order, orange, orange_fr = big_order(db)
    data = shipment_form(order, legs=[{"destination": "amazon_uk", "units": {orange: 60, orange_fr: 40}},
                                      {"destination": "private_uk", "units": {orange: 40}}])
    shipment_id = int(logged_in.post("/shipments/new", data=data, follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    page = logged_in.get(f"/shipments/{shipment_id}").text
    legs = legs_of(db, shipment_id)
    # Two destinations: each has its own dropdown and received-units form, and the shipment one.
    assert page.count("data-leg-status") == 2 and 'id="receive-shipment"' in page
    assert all(f'id="receive-leg-{leg.id}"' in page for leg in legs)
    lines = [line for leg in legs for line in leg.lines]
    logged_in.post(f"/shipments/{shipment_id}/receive", data={"line_id": [str(line.id) for line in lines],
                                                              "received": [str(line.units) for line in lines]})
    assert [leg.status for leg in legs_of(db, shipment_id)] == ["received", "received"]
    assert storage_units(db, [orange.id]) == {orange.id: 40}


def test_complete_order_pop_up_after_the_last_shipment(logged_in, db):
    order, orange, orange_fr = big_order(db)
    assert order.balance_paid_date is None
    first = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID))
    # Units still to ship: a note, no pop-up.
    assert "40 units still to ship." in unescape(first.text) and 'id="complete-prompt"' not in first.text

    last = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 40}, destination="private_uk"))
    page = unescape(last.text)
    assert f"All units of {order.po_number} are now on shipments." in page and "Mark the order as Completed?" in page
    assert 'name="balance_paid_date"' in page and "data-prompt" in page
    # Only once.
    assert 'id="complete-prompt"' not in logged_in.get(last.url.path).text

    # Mark completed needs the balance paid date (the order form's rules).
    missing = logged_in.post(f"/orders/{order.id}/complete", data={"needs_balance_paid": "1", "balance_paid_date": ""})
    assert "wasn't completed" in unescape(missing.text) and fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment"
    early = logged_in.post(f"/orders/{order.id}/complete", data={"needs_balance_paid": "1", "balance_paid_date": "01/01/2020"})
    assert "can't be before the order date" in unescape(early.text)
    paid = dates.fmt(local_today())
    logged_in.post(f"/orders/{order.id}/complete", data={"needs_balance_paid": "1", "balance_paid_date": paid})
    order = fresh(db, PurchaseOrder, order.id)
    assert order.status == "completed" and order.balance_paid_date == local_today()
    assert any(a.message == f"Balance paid date: – → {paid}" for a in order.activity)


def test_complete_order_pop_up_without_the_date_when_it_is_known(logged_in, db):
    order, orange, orange_fr = big_order(db)
    order.balance_paid_date = order.order_date
    db.commit()
    logged_in.post("/shipments/new", data=shipment_form(order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID))
    page = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 40}, destination="private_uk")).text
    assert 'id="complete-prompt"' in page and 'name="balance_paid_date"' not in page
    logged_in.post(f"/orders/{order.id}/complete")
    assert fresh(db, PurchaseOrder, order.id).status == "completed"


def test_in_transit_pop_up_when_the_freight_is_paid(logged_in, as_manager, db):
    order, orange, orange_fr = big_order(db)
    shipment_id = create(logged_in, order, {orange: 40}, destination="private_uk")
    assert 'id="transit-prompt"' not in logged_in.get(f"/shipments/{shipment_id}").text
    leg = legs_of(db, shipment_id)[0]
    today = dates.fmt(local_today())
    edit = shipment_form(order, legs=[{"id": leg.id, "destination": "private_uk", "units": {orange: 40}}],
                         freight_paid="yes", freight_paid_on=today)
    page = unescape(as_manager.post(f"/shipments/{shipment_id}/edit", data=edit).text)
    assert "Freight is paid." in page and "Change status from Booked to In transit?" in page and "Yes, in transit" in page
    assert fresh(db, Shipment, shipment_id).freight_paid_on == local_today()
    # Saving again with the same date doesn't ask again.
    assert 'id="transit-prompt"' not in as_manager.post(f"/shipments/{shipment_id}/edit", data=edit).text

    as_manager.post(f"/shipments/{shipment_id}/in-transit")
    assert legs_of(db, shipment_id)[0].status == "in_transit" and fresh(db, Shipment, shipment_id).status == "in_transit"
    assert any("Private UK: Booked → In transit" in m for m in messages(db, shipment_id))
    entry = db.scalar(select(Activity).where(Activity.message.contains("Booked → In transit")))
    assert entry.user_name == "Mia Manager"
