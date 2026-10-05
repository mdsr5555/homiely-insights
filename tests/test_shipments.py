"""Shipments, the simpler order statuses, and Storage / Transit on the Stock tab
(PLAN.md sections 6, 8 and 9)."""
import importlib.util
import re
from datetime import date, timedelta
from html import unescape
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

from app.models import (
    ORDER_STATUSES,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentLine,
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
    missing_fba_ids,
    parse_tracking,
    storage_units,
    tracking_url,
    transit_units,
)
from worker import jobs

from .test_orders import add_supplier, make_order, order_form
from .test_web import seed, tick

FBA_ID = "FBA15K2X9QZ1"


# ---------------------------------------------------------------- helpers


def add_forwarder(db, name="Fast Freight"):
    forwarder = Supplier(type="forwarder", name=name)
    db.add(forwarder)
    db.commit()
    return forwarder


def big_order(db):
    """In production: 100 × BPB-2P-O (planned 60 Amazon UK, 40 Private UK) and 40 × BPB-2P-O - Fr."""
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)
    line = order.lines[0]
    line.split_amazon_uk, line.split_private_uk = 60, 40
    line.units_per_carton, line.carton_weight_kg = 20, 12
    line.carton_length_cm, line.carton_width_cm, line.carton_height_cm = 60, 40, 40
    order.lines.append(PurchaseOrderLine(position=1, sku_id=orange_fr.id, units=40, unit_price=2))
    db.commit()
    return order, orange, orange_fr


def shipment_form(order, units, **fields):
    """Form data for the shipment form. units: {sku: units}."""
    data = {
        "order_id": str(order.id), "destination": "amazon_uk", "dispatch_date": "2026-10-05",
        "line_sku": [str(sku.id) for sku in units], "line_units": [str(n) for n in units.values()],
    }
    data.update(fields)
    return data


def create(client, order, units, **fields):
    response = client.post("/shipments/new", data=shipment_form(order, units, **fields), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    return int(response.headers["location"].rsplit("/", 1)[1])


def fresh(db, model, id_):
    db.expire_all()
    return db.get(model, id_)


# ---------------------------------------------------------------- order statuses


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
    assert set(new) <= set(ORDER_STATUSES)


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
    response = logged_in.post("/orders/new", data=order_form(supplier, [(orange, 10, "1")], deposit_paid_date="2026-10-04"))
    assert response.status_code == 400
    assert "The deposit paid date can't be before the order date." in unescape(response.text)
    response = logged_in.post("/orders/new", data=order_form(
        supplier, [(orange, 10, "1")], deposit_paid_date="2026-10-10", balance_paid_date="2026-10-09"))
    assert "The balance paid date can't be before the deposit paid date." in unescape(response.text)
    assert db.scalar(select(PurchaseOrder)) is None
    html = logged_in.get("/orders/new").text
    assert 'id="deposit_paid_date"' in html and "setPaymentMins" in html  # also checked in the browser


def test_order_status_choices(logged_in, db):
    order, orange, _ = big_order(db)
    html = logged_in.get(f"/orders/{order.id}").text
    options = html.split('name="status"')[1].split("</select>")[0]
    assert ">Draft<" in options and ">In production<" in options and ">Completed<" in options
    assert ">Shipped<" not in options  # automatic only
    logged_in.post(f"/orders/{order.id}/status", data={"status": "shipped"})
    assert fresh(db, PurchaseOrder, order.id).status == "in_production"
    # Admins can complete an order by hand.
    logged_in.post(f"/orders/{order.id}/status", data={"status": "completed"})
    assert fresh(db, PurchaseOrder, order.id).status == "completed"


# ---------------------------------------------------------------- creating shipments


def test_new_shipment_is_prefilled_from_the_order(logged_in, db):
    order, orange, orange_fr = big_order(db)
    add_forwarder(db)
    html = logged_in.get("/shipments/new").text  # step 1: choose the order
    assert f'<option value="{order.id}">PO-2026-001' in html

    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    assert "Ningbo Bags" in html and "Fast Freight" in html
    rows = html.split("data-content-row")[1:]
    # Amazon UK: the planned 60 of BPB-2P-O; BPB-2P-O - Fr has no plan, so all 40.
    assert 'name="line_units" value="60"' in rows[0] and 'data-default-private_uk="40"' in rows[0]
    assert 'name="line_units" value="40"' in rows[1]
    assert 'name="cartons" value="3"' in html  # 60 units at 20 a carton
    assert 'name="carton_length" value="60"' in html and 'name="weight_kg" value="36"' in html


def test_create_a_shipment(logged_in, db):
    order, orange, orange_fr = big_order(db)
    forwarder = add_forwarder(db)
    shipment_id = create(
        logged_in, order, {orange: 60, orange_fr: 40}, forwarder_id=str(forwarder.id), forwarder_ref="J10080025",
        fba_shipment_id="fba15k2x9qz1", courier="ups", tracking="1Z999AA1 1Z999AA2\n1Z999AA1",
        transport_mode="sea", vessel="Ever Given", voyage="025W", cartons="5", notes="Fragile",
    )
    shipment = fresh(db, Shipment, shipment_id)
    assert shipment.shipment_number == "SH-2026-001" and shipment.status == "booked"
    assert shipment.eta == date(2026, 12, 4)  # dispatch + 60 days
    assert shipment.fba_shipment_id == FBA_ID  # tidied to upper case
    assert [t.number for t in shipment.tracking] == ["1Z999AA1", "1Z999AA2"]
    assert [(line.sku_id, line.units) for line in shipment.lines] == [(orange.id, 60), (orange_fr.id, 40)]
    assert [h.to_status for h in shipment.history] == ["booked"]

    order = fresh(db, PurchaseOrder, order.id)
    assert order.shipped_units == 100 and order.status == "in_production"
    assert [line.shipped_units for line in order.lines] == [60, 40]

    page = unescape(logged_in.get(f"/shipments/{shipment_id}").text)
    for text in ["SH-2026-001", "PO-2026-001", "Amazon UK", "Fast Freight", "J10080025", "Ever Given / 025W",
                 "UPS", FBA_ID, "Fragile", "arrives in", "Created as"]:
        assert text in page, text
    assert 'href="https://www.ups.com/track?loc=en_GB&amp;tracknum=1Z999AA1"' in logged_in.get(f"/shipments/{shipment_id}").text

    order_page = logged_in.get(f"/orders/{order.id}").text
    assert "100 / 140 shipped" in order_page and "SH-2026-001" in order_page and "Create shipment" in order_page


def test_shipments_cannot_exceed_remaining_units(logged_in, db):
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60, orange_fr: 40})
    response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 41}, destination="private_uk"))
    assert response.status_code == 400
    assert "BPB-2P-O: 41 units is more than the 40 left to ship on this order." in unescape(response.text)
    response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 0}))
    assert "Add at least one unit" in unescape(response.text)
    assert db.scalar(select(Shipment).where(Shipment.seq == 2)) is None

    # The rest goes; the order becomes Shipped by itself.
    create(logged_in, order, {orange: 40}, destination="private_uk", fba_shipment_id=FBA_ID)
    order = fresh(db, PurchaseOrder, order.id)
    assert order.status == "shipped" and order.remaining_units == 0
    assert order.history[-1].to_status == "shipped" and order.history[-1].user_name == "Automatic"
    assert fresh(db, Shipment, 2).fba_shipment_id is None  # FBA IDs only for Amazon destinations
    assert "Create shipment" not in logged_in.get(f"/orders/{order.id}").text


def test_shipment_form_checks(logged_in, db):
    order, orange, _ = big_order(db)
    for fields, message in [
        ({"eta": "2026-10-01"}, "The ETA can't be before the dispatch date."),
        ({"fba_shipment_id": "12345"}, "should look like FBA15K2X9QZ1"),
        ({"tracking": "ok123 <script>"}, "doesn't look like a tracking number"),
        ({"destination": "mars"}, "Choose a destination."),
        ({"courier": "pigeon"}, "Choose a courier."),
    ]:
        response = logged_in.post("/shipments/new", data=shipment_form(order, {orange: 10}, **fields))
        assert response.status_code == 400 and message in unescape(response.text), message
    draft = make_order(db, order.supplier, orange, 10, status="draft")
    response = logged_in.post("/shipments/new", data=shipment_form(draft, {orange: 5}))
    assert "Choose an order that's in production" in unescape(response.text)
    assert db.scalar(select(Shipment)) is None


def test_order_rules_once_it_has_shipments(logged_in, db):
    order, orange, orange_fr = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60})
    # Can't cancel (or go back to draft) while it has shipments.
    logged_in.post(f"/orders/{order.id}/status", data={"status": "cancelled"})
    assert fresh(db, PurchaseOrder, order.id).status == "in_production"
    # Can't order fewer units than are already on shipments.
    data = order_form(order.supplier, [(orange, 50, "2"), (orange_fr, 40, "2")], status="in_production", order_date="2026-10-01")
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert response.status_code == 400
    assert "BPB-2P-O: 60 units are already on shipments, so the order can't have fewer." in unescape(response.text)
    # Cancelling the shipment gives the units back.
    logged_in.post(f"/shipments/{shipment_id}/status", data={"status": "cancelled"})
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


def test_transit_counts_unreceived_units_except_ones_amazon_counts(logged_in, db):
    order, orange, orange_fr = big_order(db)
    uk = create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    no_id = create(logged_in, order, {orange_fr: 40})
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 100, orange_fr.id: 40}
    assert missing_fba_ids(db, [orange.id, orange_fr.id]) == {orange_fr.id: ["SH-2026-003"]}

    # Amazon says it's shipped: those units are in Amazon's Inbound now, not Transit.
    fresh(db, Shipment, uk).amazon_status = "SHIPPED"
    db.commit()
    assert transit_units(db, [orange.id])[orange.id] == 40
    # Amazon still preparing it: it stays in Transit.
    fresh(db, Shipment, uk).amazon_status = "WORKING"
    db.commit()
    assert transit_units(db, [orange.id])[orange.id] == 100
    # Received or cancelled shipments aren't in transit.
    logged_in.post(f"/shipments/{private}/status", data={"status": "cancelled"})
    logged_in.post(f"/shipments/{no_id}/status", data={"status": "delivered"})
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 60, orange_fr.id: 40}


def test_inventory_sync_checks_fba_shipments_with_amazon(logged_in, db, monkeypatch):
    order, orange, _ = big_order(db)
    uk = create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID)
    create(logged_in, order, {orange: 40}, destination="private_uk")
    asked = []

    def fetch(ids, marketplace):
        asked.append((list(ids), marketplace))
        return {FBA_ID: "RECEIVING"}

    monkeypatch.setattr(amazon, "fetch_inbound_statuses", fetch)
    assert jobs.refresh_amazon_inbound() == 1
    assert asked == [([FBA_ID], "UK")]  # only Amazon-bound shipments with an ID
    shipment = fresh(db, Shipment, uk)
    assert shipment.amazon_status == "RECEIVING" and shipment.amazon_checked_at is not None
    assert shipment.amazon_counts_it
    assert transit_units(db, [orange.id])[orange.id] == 40

    def broken(ids, marketplace):
        raise RuntimeError("403 Unauthorized: missing role")

    monkeypatch.setattr(amazon, "fetch_inbound_statuses", broken)
    assert jobs.refresh_amazon_inbound() == 0  # logged, never raised
    assert amazon.parse_inbound_shipments(
        {"ShipmentData": [{"ShipmentId": "fba1abcde", "ShipmentStatus": "closed"}, {"ShipmentId": ""}]}
    ) == {"FBA1ABCDE": "CLOSED"}


def test_receiving_adds_private_uk_units_to_storage_and_completes_the_order(logged_in, db):
    order, orange, orange_fr = big_order(db)
    tick(db, orange)
    uk = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    assert fresh(db, PurchaseOrder, order.id).status == "shipped"

    line = db.scalar(select(ShipmentLine).where(ShipmentLine.shipment_id == private))
    response = logged_in.post(f"/shipments/{private}/receive", data={"line_id": [str(line.id)], "received": ["38"]})
    assert "BPB-2P-O: 2 short" in unescape(response.text) and "added to storage" in unescape(response.text)
    shipment = fresh(db, Shipment, private)
    assert shipment.status == "received" and shipment.lines[0].received_units == 38
    movement = db.scalar(select(StorageMovement))
    assert (movement.sku_id, movement.type, movement.quantity, movement.shipment_id) == (orange.id, "received", 38, private)
    assert storage_units(db, [orange.id]) == {orange.id: 38}
    assert fresh(db, PurchaseOrder, order.id).status == "shipped"  # the Amazon shipment isn't received yet

    # Stock card: Storage 38, Transit 60 (the Amazon shipment).
    html = logged_in.get("/stock").text
    assert re.search(r'leading-tight">Storage</div>\s*<div class="[^"]*">38</div>', html)
    assert ">60</div>" in html.split(f'href="/shipments?sku_id={orange.id}&amp;open=1"')[1].split("</a>")[0]

    # Received status can't be changed, and receiving twice is refused.
    logged_in.post(f"/shipments/{private}/status", data={"status": "in_transit"})
    assert fresh(db, Shipment, private).status == "received"

    lines = db.scalars(select(ShipmentLine).where(ShipmentLine.shipment_id == uk)).all()
    logged_in.post(f"/shipments/{uk}/receive", data={"line_id": [str(x.id) for x in lines], "received": ["60", "40"]})
    order = fresh(db, PurchaseOrder, order.id)
    assert order.status == "completed" and order.history[-1].user_name == "Automatic"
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
    create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID)
    db.add(StorageMovement(sku_id=orange.id, type="received", quantity=25))
    db.commit()
    page = logged_in.get(f"/skus/{orange.id}").text
    # 1,234 at Amazon (shared pool) + 25 in storage + 60 in transit + still in production:
    # 40 BPB-2P-O and 40 BPB-2P-O - Fr (same barcode, so counted together).
    assert "Based on 1,399 units" in page
    on_the_way = page.split('id="on-the-way"')[1].split("</section>")[0]
    assert "SH-2026-001" in on_the_way and "60 units" in on_the_way and "arrives in" in on_the_way


# ---------------------------------------------------------------- lists and permissions


def test_shipments_list_filters_and_search(logged_in, db):
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID, tracking="TRACK123", eta="2026-10-01",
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
    assert found(status="booked") == ["SH-2026-001", "SH-2026-002"]
    assert found(sku_id=orange_fr.id, open="true") == ["SH-2026-002"]
    html = logged_in.get("/shipments").text
    assert "days overdue" in html and "border-red-300" in html  # ETA 1 Oct has passed


def test_inventory_managers_can_view_shipments_only(logged_in, as_manager, db):
    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60})
    html = as_manager.get("/shipments").text
    assert "SH-2026-001" in html and 'href="/shipments/new"' not in html
    page = as_manager.get(f"/shipments/{shipment_id}").text
    assert "Mark received" not in page and "Change status" not in page and f"/shipments/{shipment_id}/edit" not in page
    assert "Create shipment" not in as_manager.get(f"/orders/{order.id}").text
    line = db.scalar(select(ShipmentLine))
    for method, path, data in [
        ("get", "/shipments/new", None),
        ("post", "/shipments/new", shipment_form(order, {orange: 10})),
        ("get", f"/shipments/{shipment_id}/edit", None),
        ("post", f"/shipments/{shipment_id}/edit", shipment_form(order, {orange: 10})),
        ("post", f"/shipments/{shipment_id}/status", {"status": "cancelled"}),
        ("post", f"/shipments/{shipment_id}/receive", {"line_id": [str(line.id)], "received": ["60"]}),
    ]:
        response = getattr(as_manager, method)(path, data=data) if data else getattr(as_manager, method)(path)
        assert response.status_code == 403, (method, path)
    shipment = fresh(db, Shipment, shipment_id)
    assert shipment.status == "booked" and shipment.total_units == 60
    assert db.scalar(select(StorageMovement)) is None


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
