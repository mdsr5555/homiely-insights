"""Shipments (one destination leg each here; several in test_legs_activity.py), order
payment dates, and Storage / Transit on the Stock tab (PLAN.md sections 6, 8 and 9)."""
import importlib.util
import re
from datetime import date, timedelta
from decimal import Decimal
from html import unescape
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

from app.models import (
    ORDER_STATUSES,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentLeg,
    StorageMovement,
    Supplier,
)
from app.services import amazon
from app.services.orders import OrderError, check_payment_dates
from app.services.shipments import (
    ShipmentError,
    arrival_note,
    clean_fba_id,
    default_contents,
    parse_tracking,
    storage_units,
    tracking_url,
    transit_units,
)
from worker import jobs

from .test_orders import add_supplier, make_order, order_form, start_order
from .test_web import seed, tick

FBA_ID = "FBA15K2X9QZ1"
STORE_ADDRESS = "Homiely storage\n1 High Street\nCoventry CV1 1AA\nUnited Kingdom"
LEG_FIELDS = {"fba_shipment_id": "fba", "courier": "courier", "tracking": "tracking", "fc_code": "fc_code", "leg_eta": "eta"}
# Every destination needs its own ETA and at least one complete carton size.
DEFAULT_LEG_ETA = "04/12/2027"  # an ETA after the helper's dispatch date (05/10/2026), still in the future
DEFAULT_CARTONS = [(1, 60, 40, 40, 12)]


# ---------------------------------------------------------------- helpers


def add_forwarder(db, name="Fast Freight"):
    forwarder = Supplier(type="forwarder", name=name)
    db.add(forwarder)
    db.commit()
    return forwarder


def big_order(db):
    """Ready for shipment: 100 × BPB-2P-O (planned 60 Amazon UK, 40 Private UK) and 40 × BPB-2P-O - Fr."""
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="ready_for_shipment")
    line = order.lines[0]
    line.split_amazon_uk, line.split_private_uk = 60, 40
    line.units_per_carton, line.carton_weight_kg = 20, 12
    line.carton_length_cm, line.carton_width_cm, line.carton_height_cm = 60, 40, 40
    order.lines.append(PurchaseOrderLine(position=1, sku_id=orange_fr.id, units=40, unit_price=2))
    db.commit()
    return order, orange, orange_fr


def leg_fields(i: int, leg: dict) -> dict:
    """Form fields for one leg: {"destination", "units": {sku: n}, "cartons": [(n, l, w, h, kg)], ...}."""
    prefix = f"leg-{i}-"
    data = {prefix + "destination": leg["destination"], prefix + "id": str(leg.get("id", ""))}
    data[prefix + "address"] = leg.get("address", STORE_ADDRESS if leg["destination"] == "private_uk" else "")
    if leg["destination"] in ("amazon_uk", "amazon_fr"):
        data[prefix + "fba"] = FBA_ID  # required for Amazon destinations (override with fba_shipment_id)
    data[prefix + "eta"] = DEFAULT_LEG_ETA  # override with leg_eta
    for key, name in LEG_FIELDS.items():
        if key in leg:
            data[prefix + name] = leg[key]
    for sku, units in leg["units"].items():
        data[f"{prefix}units-{sku.id}"] = str(units)
    cartons = leg.get("cartons", DEFAULT_CARTONS)  # cartons=[] posts none
    for n, name in enumerate(("count", "length", "width", "height", "weight")):
        if cartons:
            data[f"{prefix}carton-{name}"] = [str(c[n]) for c in cartons]
    return data


def shipment_form(order, units=None, destination="amazon_uk", legs=None, **fields):
    """Form data for the shipment form: one leg (units / destination / leg fields), or `legs`."""
    leg_keys = {k: fields.pop(k) for k in list(fields) if k in LEG_FIELDS or k in ("address", "cartons")}
    if legs is None:
        legs = [{"destination": destination, "units": units, **leg_keys}]
    from sqlalchemy.orm import object_session
    db = object_session(order)
    forwarder = db.scalar(select(Supplier).where(Supplier.type == "forwarder"))
    if forwarder is None:
        forwarder = add_forwarder(db)
    data = {"order_id": str(order.id), "dispatch_date": "2026-10-05", "forwarder_id": str(forwarder.id)}
    for i, leg in enumerate(legs):
        data.update(leg_fields(i, leg))
    data.update(fields)
    return data


def create(client, order, units=None, **fields):
    response = client.post("/shipments/new", data=shipment_form(order, units, **fields), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    return int(response.headers["location"].rsplit("/", 1)[1])


def legs_of(db, shipment_id):
    db.expire_all()
    return db.scalars(select(ShipmentLeg).where(ShipmentLeg.shipment_id == shipment_id).order_by(ShipmentLeg.position)).all()


def receive(client, db, shipment_id, received, leg=0):
    """Mark one leg received with these units (one per line, in order)."""
    the_leg = legs_of(db, shipment_id)[leg]
    lines = sorted(the_leg.lines, key=lambda line: line.position)
    return client.post(
        f"/shipments/{shipment_id}/legs/{the_leg.id}/receive",
        data={"line_id": [str(line.id) for line in lines], "received": [str(n) for n in received]},
    )


def set_leg(client, db, shipment_id, status, leg=0):
    the_leg = legs_of(db, shipment_id)[leg]
    return client.post(f"/shipments/{shipment_id}/legs/{the_leg.id}/status", data={"status": status})


def fresh(db, model, id_):
    db.expire_all()
    return db.get(model, id_)


# ---------------------------------------------------------------- order statuses and payments


def test_status_migration_maps_old_statuses():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0010_shipments_and_order_statuses.py"
    spec = importlib.util.spec_from_file_location("migration_0010", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = create_engine("sqlite://")
    old = ["draft", "confirmed", "in_production", "ready", "partly_shipped", "shipped", "closed", "cancelled"]
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, status TEXT)")
        for i, status in enumerate(old, 1):
            conn.exec_driver_sql(f"INSERT INTO purchase_orders VALUES ({i}, '{status}')")
        for statement in migration.status_updates():
            conn.exec_driver_sql(statement)
        new = [row[0] for row in conn.exec_driver_sql("SELECT status FROM purchase_orders ORDER BY id")]
    assert new == ["draft", "in_production", "in_production", "in_production", "in_production",
                   "shipped", "completed", "cancelled"]
    # Migrations 0011 and 0013 then turn Draft and Shipped into today's statuses.
    assert set(new) <= set(ORDER_STATUSES) | {"draft", "shipped"}


def test_payment_dates_cannot_be_before_the_order():
    order_day = date(2026, 10, 5)
    check_payment_dates(order_day, order_day, order_day + timedelta(days=30))
    check_payment_dates(order_day, None, None)
    for deposit, balance, message in [
        (order_day - timedelta(days=1), None, "deposit paid date can't be before the order date"),
        (None, order_day - timedelta(days=1), "balance paid date can't be before the order date"),
        (order_day + timedelta(days=5), order_day + timedelta(days=4), "balance paid date can't be before the deposit"),
    ]:
        with pytest.raises(OrderError, match=message):
            check_payment_dates(order_day, deposit, balance)


def test_order_form_refuses_early_payment_dates(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    submit = f"/orders/{order.id}/submit"
    response = logged_in.post(submit, data=order_form(supplier, [(orange, 10, "1")], deposit_paid_date="2026-10-04"))
    assert response.status_code == 400
    assert "The deposit paid date can't be before the order date." in unescape(response.text)
    response = logged_in.post(submit, data=order_form(
        supplier, [(orange, 10, "1")], deposit_paid_date="2026-10-10", balance_paid_date="2026-10-09"))
    assert "The balance paid date can't be before the deposit paid date." in unescape(response.text)
    assert fresh(db, PurchaseOrder, order.id).status == "finding_supplier"
    html = logged_in.get(submit).text
    assert 'id="deposit_paid_date"' in html and "checkDates" in html  # also checked in the browser


# ---------------------------------------------------------------- creating shipments


def test_new_shipment_is_prefilled_from_the_order(logged_in, db):
    order, orange, orange_fr = big_order(db)
    add_forwarder(db)
    html = logged_in.get("/shipments/new").text  # step 1: choose the order
    assert f'<option value="{order.id}">PO-2026-001' in html

    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    assert "Ningbo Bags" in html and "Fast Freight" in html
    # The packing list from the order's packing details: BPB-2P-O, 100 units at 20 per carton =
    # 5 cartons of 60×40×40 at 12 kg; BPB-2P-O - Fr has none yet (to fill in).
    types = re.findall(r'<div class="rounded-lg border[^"]*" data-type-row>(.*?)data-remove-type', html, re.S)
    assert len(types) == 3  # the two, and the "+ Add carton type" template
    assert 'name="ct-cartons" value="5"' in types[0] and 'name="ct-upc" value="20"' in types[0]
    assert 'name="ct-length" value="60"' in types[0] and 'name="ct-weight" value="12.00"' in types[0]
    assert f'<option value="{orange_fr.id}" selected' in types[1] and 'name="ct-upc" value=""' in types[1]
    assert f'name="ship-{orange.id}" value="100"' in html and f'name="ship-{orange_fr.id}" value="40"' in html
    # One leg per destination in the planned split, with the cartons of its planned units:
    # Amazon UK 60 (3 cartons), Private UK 40 (2 cartons).
    assert re.search(r'name="leg-1-destination"[^>]*>.*?<option value="private_uk" selected', html, re.S)
    assert re.search(r'name="leg-0-content-type"[^>]*data-value="n0"', html) and 'name="leg-0-content-cartons" value="3"' in html
    assert 'name="leg-1-content-cartons" value="2"' in html
    assert 'id="leg-template"' in html and 'id="content-template"' in html and 'id="type-template"' in html


def test_create_a_shipment(logged_in, db):
    order, orange, orange_fr = big_order(db)
    forwarder = add_forwarder(db)
    shipment_id = create(
        logged_in, order, {orange: 60, orange_fr: 40}, forwarder_id=str(forwarder.id), forwarder_ref="J10080025",
        fba_shipment_id="fba15k2x9qz1", courier="ups", tracking="1Z999AA1 1Z999AA2\n1Z999AA1",
        transport_mode="sea", vessel="Ever Given", voyage="025W", cartons=[(5, 60, 40, 40, 12)], notes="Fragile",
    )
    shipment = fresh(db, Shipment, shipment_id)
    leg = shipment.legs[0]
    assert shipment.shipment_number == "SH-2026-001" and shipment.status == "booked"
    assert leg.eta == date(2027, 12, 4) and shipment.eta == leg.eta  # the shipment's ETA is its earliest leg's
    assert leg.fba_shipment_id == FBA_ID  # tidied to upper case
    assert [t.number for t in leg.tracking] == ["1Z999AA1", "1Z999AA2"]
    assert [(line.sku_id, line.units) for line in leg.lines] == [(orange.id, 60), (orange_fr.id, 40)]
    assert (leg.total_cartons, leg.total_weight, leg.total_cbm) == (5, 60, Decimal("0.48"))

    order = fresh(db, PurchaseOrder, order.id)
    assert order.shipped_units == 100 and order.status == "ready_for_shipment"  # statuses only change by hand
    assert [line.shipped_units for line in order.lines] == [60, 40]

    page = unescape(logged_in.get(f"/shipments/{shipment_id}").text)
    for text in ["SH-2026-001", "PO-2026-001", "Amazon UK", "Fast Freight", "J10080025", "Ever Given / 025W",
                 "UPS", FBA_ID, "Fragile", "arrives in", "Shipment SH-2026-001 created: Amazon UK (100 units)"]:
        assert text in page, text
    assert 'href="https://www.ups.com/track?loc=en_GB&amp;tracknum=1Z999AA1"' in logged_in.get(f"/shipments/{shipment_id}").text

    order_page = logged_in.get(f"/orders/{order.id}").text
    assert "100 / 140 on shipments" in order_page and "SH-2026-001" in order_page and "Create shipment" in order_page


def test_shipments_cannot_exceed_remaining_units(logged_in, db):
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60, orange_fr: 40})
    response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 41}, destination="private_uk"))
    assert response.status_code == 400
    assert "BPB-2P-O: 41 units across the destinations is more than the 40 left to ship on this order." in unescape(response.text)
    response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 0}))
    assert "Destination 1 (Amazon UK): add at least one unit, or remove this destination." in unescape(response.text)
    assert db.scalar(select(Shipment).where(Shipment.seq == 2)) is None

    # The rest goes; the order's status doesn't change by itself.
    second = create(logged_in, order, {orange: 40}, destination="private_uk", fba_shipment_id=FBA_ID)
    order = fresh(db, PurchaseOrder, order.id)
    assert order.status == "ready_for_shipment" and order.remaining_units == 0
    assert order.history == []
    assert legs_of(db, second)[0].fba_shipment_id is None  # FBA IDs only for Amazon destinations
    assert "Create shipment" not in logged_in.get(f"/orders/{order.id}").text


def test_shipment_form_checks(logged_in, db):
    order, orange, _ = big_order(db)
    for fields, message in [
        ({"leg_eta": "01/10/2026"}, "Destination 1 (Amazon UK): the ETA can't be before the dispatch date."),
        ({"leg_eta": ""}, "Destination 1 (Amazon UK): enter its ETA (DD/MM/YYYY)."),
        ({"leg_eta": "31/02/2027"}, "isn't a real date"),
        ({"leg_eta": "2027/01/01"}, "must be a date like 25/12/2026 (DD/MM/YYYY)"),
        ({"dispatch_date": "5th Oct"}, "The dispatch date must be a date like 25/12/2026"),
        ({"cartons": []}, "Destination 1 (Amazon UK): add its cartons"),
        ({"cartons": [(2, 60, 40, 0, 12)]}, "Destination 1 (Amazon UK), carton size 1: enter the number of cartons, all three dimensions and the weight per carton (each above 0)."),
        ({"cartons": [(2, 60, 40, 40, "")]}, "carton size 1: enter the number of cartons"),
        ({"fba_shipment_id": "12345"}, "should start with FBA, like FBA15K2X9QZ1"),
        ({"fba_shipment_id": ""}, "Destination 1 (Amazon UK): enter the FBA shipment ID"),
        ({"tracking": "ok123 <script>"}, "doesn't look like a tracking number"),
        ({"destination": "mars"}, "Destination 1: choose Amazon UK, Amazon FR, Private UK or Other."),
        ({"courier": "pigeon"}, "Destination 1 (Amazon UK): choose a courier."),
        ({"destination": "private_uk", "address": "Somewhere nice"}, "The Private UK address needs a UK postcode."),
        ({"destination": "private_uk", "address": " "}, "Enter the full delivery address for Private UK."),
        ({"cartons": [("", 60, 40, 40, 12)]}, "enter the number of cartons"),
    ]:
        response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 10}, **fields))
        assert response.status_code == 400 and message in unescape(response.text), message
    not_ready = make_order(db, order.supplier, orange, 10, status="in_production")
    response = logged_in.post("/shipments/new", data=shipment_form(not_ready, {orange: 5}))
    assert "Choose an order that's ready for shipment" in unescape(response.text)
    assert db.scalar(select(Shipment)) is None


def test_order_rules_once_it_has_shipments(logged_in, db):
    order, orange, orange_fr = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60})
    # An order with shipments can't be cancelled.
    logged_in.post(f"/orders/{order.id}/cancel")
    assert fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment"
    # Can't order fewer units than are already on shipments.
    data = order_form(order.supplier, [(orange, 50, "2"), (orange_fr, 40, "2")], order_date="2026-10-01")
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert response.status_code == 400
    assert "BPB-2P-O: 60 units are already on shipments, so the order can't have fewer." in unescape(response.text)
    # Cancelling the shipment gives the units back.
    logged_in.post(f"/shipments/{shipment_id}/cancel")
    order = fresh(db, PurchaseOrder, order.id)
    assert order.shipped_units == 0 and fresh(db, Shipment, shipment_id).status == "cancelled"


# ---------------------------------------------------------------- tracking, FBA IDs, ETA


def test_tracking_numbers_and_links():
    assert parse_tracking("A123 B456\nA123, C789;D-000") == ["A123", "B456", "C789", "D-000"]
    assert parse_tracking("  \n ") == []
    with pytest.raises(ShipmentError):
        parse_tracking("javascript:alert(1)")
    assert tracking_url("ups", "1Z999") == "https://www.ups.com/track?loc=en_GB&tracknum=1Z999"
    assert tracking_url("royal_mail", "AB1/2") == "https://www.royalmail.com/track-your-item#/tracking-results/AB1%2F2"
    for courier in ("dpd", "dhl", "fedex", "evri"):
        assert tracking_url(courier, "X1").startswith("https://")
    assert tracking_url("other", "X1") is None and tracking_url(None, "X1") is None


def test_fba_ids_and_arrival_notes():
    assert clean_fba_id(" fba15k2x9qz1 ", "amazon_fr") == FBA_ID
    assert clean_fba_id(FBA_ID, "private_uk") is None
    assert clean_fba_id("", "amazon_uk") is None
    with pytest.raises(ShipmentError):
        clean_fba_id("FBA!", "amazon_uk")
    today = date(2026, 10, 5)
    assert arrival_note(today + timedelta(days=12), today) == ("arrives in 12 days", False)
    assert arrival_note(today + timedelta(days=1), today) == ("arrives tomorrow", False)
    assert arrival_note(today, today) == ("arrives today", False)
    assert arrival_note(today - timedelta(days=3), today) == ("3 days overdue", True)
    assert arrival_note(None, today) == ("no ETA", False)


def test_default_contents_follow_the_planned_split(db):
    order, orange, orange_fr = big_order(db)
    assert default_contents(order, "amazon_uk") == {orange.id: 60, orange_fr.id: 40}
    assert default_contents(order, "private_uk") == {orange.id: 40, orange_fr.id: 40}
    assert default_contents(order, "amazon_fr") == {orange.id: 0, orange_fr.id: 40}  # planned 0 for FR


# ---------------------------------------------------------------- transit, Amazon inbound, storage


def test_transit_counts_only_private_uk_legs_not_yet_received(logged_in, db):
    order, orange, orange_fr = big_order(db)
    uk = create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    no_id = create(logged_in, order, {orange_fr: 40})
    legs_of(db, no_id)[0].fba_shipment_id = None  # saved before FBA IDs were required
    db.commit()
    # Amazon-bound legs never count: Amazon reports those units in its own Inbound.
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 40, orange_fr.id: 0}
    assert "FBA ID missing" in logged_in.get("/shipments").text
    assert "FBA ID missing" in logged_in.get(f"/shipments/{no_id}").text
    # Its next edit has to add one.
    response = logged_in.post(f"/shipments/{no_id}/edit", data=shipment_form(
        order, {orange_fr: 40}, fba_shipment_id="", **{"leg-0-id": str(legs_of(db, no_id)[0].id)}))
    assert "Destination 1 (Amazon UK): enter the FBA shipment ID" in unescape(response.text)

    # Whatever Amazon says about its shipment, it stays out of Transit.
    for status in ("WORKING", "SHIPPED", None):
        legs_of(db, uk)[0].amazon_status = status
        db.commit()
        assert transit_units(db, [orange.id])[orange.id] == 40
    # Delivered (not yet received) still counts; cancelled doesn't.
    set_leg(logged_in, db, private, "delivered")
    assert transit_units(db, [orange.id])[orange.id] == 40
    logged_in.post(f"/shipments/{private}/cancel")
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}


def test_inventory_sync_checks_fba_legs_with_amazon(logged_in, db, monkeypatch):
    order, orange, _ = big_order(db)
    uk = create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID)
    create(logged_in, order, {orange: 40}, destination="private_uk")
    asked = []

    def fetch(ids, marketplace):
        asked.append((list(ids), marketplace))
        return {FBA_ID: amazon.InboundShipment(FBA_ID, "RECEIVING", "BHX4")}

    monkeypatch.setattr(amazon, "fetch_inbound_details", fetch)
    assert jobs.refresh_amazon_inbound() == 1
    assert asked == [([FBA_ID], "UK")]  # only Amazon legs with an ID
    leg = legs_of(db, uk)[0]
    assert leg.amazon_status == "RECEIVING" and leg.amazon_checked_at is not None and leg.fc_code == "BHX4"
    assert leg.amazon_counts_it
    assert transit_units(db, [orange.id])[orange.id] == 40

    def broken(ids, marketplace):
        raise RuntimeError("403 Unauthorized: missing role")

    monkeypatch.setattr(amazon, "fetch_inbound_details", broken)
    assert jobs.refresh_amazon_inbound() == 0  # logged, never raised
    details = amazon.parse_inbound_details(
        {"ShipmentData": [{"ShipmentId": "fba1abcde", "ShipmentStatus": "closed", "DestinationFulfillmentCenterId": "ltn1"},
                          {"ShipmentId": ""}]}
    )
    assert details == {"FBA1ABCDE": amazon.InboundShipment("FBA1ABCDE", "CLOSED", "LTN1")}
    assert amazon.parse_inbound_shipments({"ShipmentData": [{"ShipmentId": "FBA1", "ShipmentStatus": "SHIPPED"}]}) == {"FBA1": "SHIPPED"}


def test_receiving_adds_private_uk_units_to_storage_and_suggests_completing(logged_in, as_manager, db, storage_on):
    order, orange, orange_fr = big_order(db)
    tick(db, orange)
    uk = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")

    response = receive(logged_in, db, private, [38])
    assert "BPB-2P-O: 2 short" in unescape(response.text) and "added to storage" in unescape(response.text)
    shipment = fresh(db, Shipment, private)
    assert shipment.status == "received" and shipment.legs[0].lines[0].received_units == 38
    movement = db.scalar(select(StorageMovement))
    assert (movement.sku_id, movement.type, movement.quantity, movement.shipment_id) == (orange.id, "received", 38, private)
    assert storage_units(db, [orange.id]) == {orange.id: 38}
    assert fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment"

    # Stock card: Storage 38, Transit 0 (the Amazon shipment is in Amazon's Inbound, not here).
    html = logged_in.get("/stock?view=unmapped").text
    assert re.search(r'leading-tight">Storage</div>\s*<div class="[^"]*">38</div>', html)
    assert ">0</div>" in html.split(f'href="/shipments?sku_id={orange.id}&amp;open=1"')[1].split("</a>")[0]

    # A received leg can't change status (only super admins: test_shipment_status_dropdowns), and
    # can't be received twice.
    set_leg(as_manager, db, private, "in_transit")
    assert legs_of(db, private)[0].status == "received"
    assert "already been received" in unescape(receive(logged_in, db, private, [40]).text)

    receive(logged_in, db, uk, [60, 40])
    order = fresh(db, PurchaseOrder, order.id)
    assert order.status == "ready_for_shipment" and order.history == []  # completed only by hand
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Every unit is planned on a shipment destination." in page and "Mark as completed" in page
    assert len(db.scalars(select(StorageMovement)).all()) == 1  # Amazon units don't go to storage


def test_storage_ledger_counts_from_the_latest_count(db):
    orange, *_ = seed(db)
    for kind, quantity in [("received", 10), ("count", 5), ("received", 3), ("adjust", -1)]:
        db.add(StorageMovement(sku_id=orange.id, type=kind, quantity=quantity))
        db.flush()
    db.commit()
    assert storage_units(db, [orange.id]) == {orange.id: 7}
    assert storage_units(db, []) == {}


def test_storage_and_transit_count_in_the_pipeline(logged_in, db):
    order, orange, _ = big_order(db)
    tick(db, orange)
    create(logged_in, order, {orange: 60}, destination="private_uk")  # to our storage unit: Transit
    db.add(StorageMovement(sku_id=orange.id, type="received", quantity=25))
    db.commit()
    page = logged_in.get(f"/skus/{orange.id}").text
    # 1,234 at Amazon (shared pool) + 25 in storage + 60 in transit to Private UK + still to be made:
    # 40 BPB-2P-O and 40 BPB-2P-O - Fr (same barcode, so counted together).
    assert "Based on 1,399 units" in page
    on_the_way = page.split('id="on-the-way"')[1].split("</section>")[0]
    assert "SH-2026-001" in on_the_way and "60 units" in on_the_way and "arrives in" in on_the_way


# ---------------------------------------------------------------- lists and permissions


def test_shipments_list_filters_and_search(logged_in, db):
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID, tracking="TRACK123", leg_eta="01/10/2026",
           dispatch_date="2026-09-01")
    create(logged_in, order, {orange_fr: 40}, destination="private_uk")

    def found(**params):
        html = logged_in.get("/shipments", params=params).text
        return [n for n in ("SH-2026-001", "SH-2026-002") if n in html]

    assert found() == ["SH-2026-001", "SH-2026-002"]
    assert found(destination="private_uk") == ["SH-2026-002"]
    assert found(q="track123") == ["SH-2026-001"]
    assert found(q="BPB-2P-O - Fr") == ["SH-2026-002"]
    assert found(q="PO-2026-001") == ["SH-2026-001", "SH-2026-002"]
    assert found(q=FBA_ID.lower()) == ["SH-2026-001"]
    assert found(status="booked") == ["SH-2026-001", "SH-2026-002"]
    assert found(sku_id=orange_fr.id, open="true") == ["SH-2026-002"]
    html = logged_in.get("/shipments").text
    assert "days overdue" in html and "border-red-300" in html  # ETA 1 Oct has passed


def test_inventory_managers_create_and_receive_shipments_but_cannot_cancel_or_delete(logged_in, as_manager, db):
    order, orange, _ = big_order(db)
    html = as_manager.get("/shipments").text
    assert 'href="/shipments/new"' in html
    shipment_id = create(as_manager, order, {orange: 60})
    page = as_manager.get(f"/shipments/{shipment_id}").text
    assert "Mark received" in page and "Change status" in page and f"/shipments/{shipment_id}/edit" in page
    assert "Cancel shipment" not in page and "delete-dialog" not in page
    assert as_manager.post(f"/shipments/{shipment_id}/cancel").status_code == 403
    assert as_manager.post(f"/shipments/{shipment_id}/delete", data={"confirm": "SH-2026-001"}).status_code == 403
    receive(as_manager, db, shipment_id, [60])
    assert fresh(db, Shipment, shipment_id).status == "received"


def test_products_show_fba_only_unless_show_fbm(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    orange.fulfillment_channel = "FBA"
    orange_fr.fulfillment_channel = "FBM"
    db.commit()
    html = logged_in.get("/products").text
    assert ">BPB-2P-O</a>" in html and ">BPB-2P-O - Fr</a>" not in html and "FBA only" in html
    assert 'id="fbm"' in html and "change from:#fbm" in html
    html = logged_in.get("/products", params={"fbm": "true"}).text
    assert ">BPB-2P-O - Fr</a>" in html and "FBA only" not in html
