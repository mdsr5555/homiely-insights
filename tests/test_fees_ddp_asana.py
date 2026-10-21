"""Order fees, DDP delivery destinations, required FBA shipment IDs, and one Asana task that
follows an order from Finding supplier to Completed (PLAN.md sections 6 and 9)."""
import importlib.util
from datetime import UTC, datetime
from decimal import Decimal
from html import unescape
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

from app.models import CompanyProfile, DdpDestination, PurchaseOrder
from app.services import asana
from app.services.shipments import ShipmentError, required_fba_id

from .test_legs_activity import AMAZON_FR
from .test_order_stages import asana_on  # noqa: F401  (fixture)
from .test_orders import add_supplier, make_order, order_form, start_order
from .test_shipments import FBA_ID, add_forwarder, big_order, create, receive
from .test_super_admin_ddp import AMAZON_ADDRESS, STORE_ADDRESS, ddp_order, dest_fields, receive_delivery
from .test_web import seed

FR_FBA_ID = "FBA15K2X9QZ2"


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def load_migration(name):
    path = Path(__file__).parents[1] / "migrations" / "versions" / name
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


# ---------------------------------------------------------------- fees


def test_fees_add_to_the_order_total_deposit_and_balance(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    submit = f"/orders/{order.id}/submit"
    html = logged_in.get(submit).text
    assert 'name="labelling_fee" value="0.00"' in html and 'name="platform_fee" value="0.00"' in html
    assert "Rarely used" not in html and "Platform fee" in html

    for fields, message in [
        ({"labelling_fee": "-1"}, "Labelling fee can't be negative."),
        ({"platform_fee": "lots"}, "Platform fee must be a number."),
        # The deposit is checked against the full total: goods 250 + fees 37.50 = 287.50.
        ({"labelling_fee": "25", "platform_fee": "12.5", "deposit_type": "amount", "deposit_value": "290"},
         "The deposit can't be more than the order total."),
    ]:
        response = logged_in.post(submit, data=order_form(supplier, [(orange, 100, "2.50")], **fields))
        assert response.status_code == 400 and message in unescape(response.text), message

    response = logged_in.post(submit, data=order_form(supplier, [(orange, 100, "2.50")], labelling_fee="25",
                                                       platform_fee="12.5"), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    assert order.goods_total == Decimal("250") and order.fees_total == Decimal("37.5")
    assert order.total_value == Decimal("287.50")
    assert order.deposit_amount == Decimal("86.25") and order.balance_amount == Decimal("201.25")  # 30% of the total

    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    for text in ["Labelling fee", "$25.00", "Platform fee", "$12.50", "$287.50", "$86.25", "$201.25",
                 "Labelling fee: 0.00 → 25.00", "Platform fee: 0.00 → 12.50"]:
        assert text in page, text


def test_fee_lines_only_show_when_above_zero(logged_in, db):
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 100)
    order.platform_fee = Decimal("5")
    db.commit()
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Platform fee" in page and "Labelling fee" not in page


def test_fees_are_locked_for_inventory_managers_after_submission(logged_in, as_manager, as_admin, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)  # in production
    html = as_manager.get(f"/orders/{order.id}/edit").text
    payments = html.split(">Payments</h2>")[0].rsplit("<fieldset", 1)[1]
    assert payments.lstrip().startswith("disabled")  # the Payments box (with the fees) is read-only
    as_manager.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")], labelling_fee="99"))
    assert fresh(db, order.id).labelling_fee == 0
    as_admin.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")], labelling_fee="5"))
    assert fresh(db, order.id).labelling_fee == Decimal("5")


# ---------------------------------------------------------------- DDP delivery destinations


def ddp_form(supplier, orange, orange_fr, *destinations, **fields):
    data = order_form(supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP",
                      line_uk=["60", ""], line_fr=["", "40"], line_private=["40", ""], **fields)
    data.update(dest_fields(*destinations))
    return data


def test_ddp_delivery_destinations_are_checked(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    db.add(CompanyProfile(id=1, legal_name="Shopping Centre Limited", address="1 High Street", city="Coventry",
                          postcode="CV1 1AA", country="United Kingdom"))
    db.commit()
    order = start_order(logged_in, db, [(orange, 100), (orange_fr, 40)])
    submit = f"/orders/{order.id}/submit"
    html = unescape(logged_in.get(submit).text)
    assert 'id="ddp-destinations"' in html and "Add destination" in html and 'id="ddp-template"' in html
    # No split saved yet: one Private UK row with our address, ready to edit.
    assert "Shopping Centre Limited\n1 High Street\nCoventry\nCV1 1AA" in html

    uk = ("amazon_uk", {orange: 60}, AMAZON_ADDRESS, FBA_ID)
    for destinations, message in [
        ((), "For DDP, add at least one delivery destination"),
        ((("mars", {orange: 1}, AMAZON_ADDRESS, ""),), "Delivery destination 1: choose Amazon UK, Amazon FR or Private UK."),
        ((("amazon_uk", {orange: 60}, AMAZON_ADDRESS, ""),), "Delivery destination 1 (Amazon UK): enter the FBA shipment ID"),
        ((("amazon_uk", {orange: 60}, AMAZON_ADDRESS, "12345"),), "should start with FBA, like FBA15K2X9QZ1"),
        ((uk, ("amazon_fr", {orange_fr: 40}, AMAZON_ADDRESS, FR_FBA_ID)), "The Amazon FR address needs a French postcode (5 digits)."),
        ((("private_uk", {orange: 40}, "Coventry", ""),), "Delivery destination 1 (Private UK): The Private UK address needs a UK postcode."),
        ((("private_uk", {orange: 40}, "", ""),), "Enter the full delivery address for Private UK."),
        ((uk, ("private_uk", {orange: 41}, STORE_ADDRESS, "")), "BPB-2P-O: 101 units packed, more than the 100 on the order."),
        ((uk, ("private_uk", {orange: 39}, STORE_ADDRESS, "")), "BPB-2P-O: 99 of 100 units packed: 1 units not packed."),
    ]:
        response = logged_in.post(submit, data=ddp_form(supplier, orange, orange_fr, *destinations))
        assert response.status_code == 400 and message in unescape(response.text), message
    assert fresh(db, order.id).status == "finding_supplier"

    response = logged_in.post(submit, data=ddp_form(
        supplier, orange, orange_fr, uk, ("amazon_fr", {orange_fr: 40}, AMAZON_FR, FR_FBA_ID.lower()),
        ("private_uk", {orange: 40}, STORE_ADDRESS, "FBA99999999")), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    assert [(d.destination, d.fba_shipment_id, [(line.sku_id, line.units) for line in d.lines]) for d in order.ddp_destinations] == [
        ("amazon_uk", FBA_ID, [(orange.id, 60)]),
        ("amazon_fr", FR_FBA_ID, [(orange_fr.id, 40)]),  # tidied to upper case
        ("private_uk", None, [(orange.id, 40)]),  # FBA IDs only for Amazon
    ]
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    for text in ["Delivery destinations", FR_FBA_ID, "91090 Lisses", "Hams Hall", "DDP destination 1 (Amazon UK) added (60 units)"]:
        assert text in page, text
    assert "Create shipment" not in page and "FBA ID missing" not in page
    # DDP orders have their own Supplier Agreement (DDP).
    assert "data-ddp-agreement" in page and "Importer of record" in page


def test_ddp_destinations_can_be_changed_by_anyone_until_received(logged_in, as_manager, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    supplier = order.supplier
    uk_id, private_id = [d.id for d in order.ddp_destinations]

    # Inventory managers can't change the money, but can change where it's delivered.
    html = as_manager.get(f"/orders/{order.id}/edit").text
    assert 'name="dest-0-fba"' in html
    assert "disabled" not in html.split('id="ddp-destinations"')[1].split(">")[0]
    data = order_form(supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], labelling_fee="99")
    data.update(dest_fields(("amazon_uk", {orange: 50}, AMAZON_ADDRESS, FBA_ID, uk_id),
                            ("private_uk", {orange: 50, orange_fr: 40}, STORE_ADDRESS, "", private_id)))
    response = as_manager.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    assert order.labelling_fee == 0 and order.incoterm == "DDP"
    assert [(d.id, d.total_units) for d in order.ddp_destinations] == [(uk_id, 50), (private_id, 90)]

    # Once a destination is received it can't change, and still counts against the order.
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "2026-10-06", "ddp_eta": "2026-11-20"})
    receive_delivery(logged_in, order, fresh(db, order.id).ddp_destinations[1], [50, 40])
    data = order_form(supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP")
    order = fresh(db, order.id)
    data.update(dest_fields(("amazon_uk", {orange: 51}, AMAZON_ADDRESS, FBA_ID, uk_id), keep=order))
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert "BPB-2P-O: 101 units packed, more than the 100 on the order." in unescape(response.text)
    data = order_form(supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="FOB")
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert "Some delivery destinations have been received, so the incoterm can't change from DDP." in unescape(response.text)
    # Leaving out the received one keeps it (its carton types are posted again, as the form does).
    data = order_form(supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP")
    data.update(dest_fields(("amazon_uk", {orange: 50}, "Amazon LTN1\n1 Airport Way\nLuton LU1 3AA", FBA_ID, uk_id), keep=order))
    response = logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    assert [(d.id, d.total_units, d.received) for d in order.ddp_destinations] == [(private_id, 90, True), (uk_id, 50, False)]
    assert "Luton" in order.ddp_destinations[1].address


def test_ddp_amazon_destinations_without_an_fba_id_are_flagged(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    uk = order.ddp_destinations[0]
    uk.fba_shipment_id = None  # saved before FBA IDs were required
    db.commit()
    assert "FBA ID missing" in logged_in.get(f"/orders/{order.id}").text
    data = order_form(order.supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP")
    data.update(dest_fields(("amazon_uk", {orange: 60}, AMAZON_ADDRESS, "", uk.id)))
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert "Delivery destination 1 (Amazon UK): enter the FBA shipment ID" in unescape(response.text)


def test_migration_gives_ddp_orders_their_destinations():
    migration = load_migration("0014_fees_ddp_destinations.py")
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, incoterm TEXT, status TEXT, "
            "ddp_address_amazon_uk TEXT, ddp_address_amazon_fr TEXT, ddp_address_private_uk TEXT)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, order_id INTEGER, position INTEGER, "
            "sku_id INTEGER, split_amazon_uk INTEGER, split_amazon_fr INTEGER, split_private_uk INTEGER)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE ddp_destinations (id INTEGER PRIMARY KEY, order_id INTEGER, position INTEGER, "
            "destination TEXT, address TEXT, received_at TIMESTAMP)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE ddp_destination_lines (id INTEGER PRIMARY KEY, destination_id INTEGER, position INTEGER, "
            "sku_id INTEGER, units INTEGER, received_units INTEGER)"
        )
        conn.exec_driver_sql("INSERT INTO purchase_orders VALUES (1, 'DDP', 'in_production', 'Amazon BHX4 B46 1DL', NULL, NULL)")
        conn.exec_driver_sql("INSERT INTO purchase_orders VALUES (2, 'FOB', 'in_production', NULL, NULL, NULL)")
        conn.exec_driver_sql("INSERT INTO purchase_orders VALUES (3, 'DDP', 'completed', NULL, 'Amazon ORY1 91090', NULL)")
        conn.exec_driver_sql("INSERT INTO purchase_order_lines VALUES (1, 1, 0, 5, 60, NULL, 40)")
        conn.exec_driver_sql("INSERT INTO purchase_order_lines VALUES (2, 1, 1, 6, NULL, NULL, 10)")
        conn.exec_driver_sql("INSERT INTO purchase_order_lines VALUES (3, 2, 0, 5, 50, NULL, NULL)")
        conn.exec_driver_sql("INSERT INTO purchase_order_lines VALUES (4, 3, 0, 5, NULL, 20, NULL)")
        for statement in migration.destination_inserts():
            conn.exec_driver_sql(statement)
        destinations = {
            row[0]: row[1:]
            for row in conn.exec_driver_sql(
                "SELECT id, order_id, position, destination, address, received_at IS NOT NULL FROM ddp_destinations"
            )
        }
        lines = list(conn.exec_driver_sql(
            "SELECT destination_id, sku_id, units, received_units FROM ddp_destination_lines ORDER BY destination_id, sku_id"
        ))
    assert sorted(destinations.values()) == [
        (1, 0, "amazon_uk", "Amazon BHX4 B46 1DL", 0),
        (1, 2, "private_uk", None, 0),
        (3, 1, "amazon_fr", "Amazon ORY1 91090", 1),  # completed: already received
    ]
    by_destination = {(destinations[d][0], destinations[d][2]): [] for d in destinations}
    for destination_id, sku_id, units, received in lines:
        by_destination[(destinations[destination_id][0], destinations[destination_id][2])].append((sku_id, units, received))
    assert by_destination == {
        (1, "amazon_uk"): [(5, 60, None)],
        (1, "private_uk"): [(5, 40, None), (6, 10, None)],
        (3, "amazon_fr"): [(5, 20, 20)],
    }


# ---------------------------------------------------------------- FBA shipment IDs


def test_fba_ids_are_required_for_amazon_destinations(logged_in, db):
    assert required_fba_id(" fba15k2x9qz1 ", "amazon_uk", "X") == FBA_ID
    assert required_fba_id("", "private_uk", "X") is None
    with pytest.raises(ShipmentError, match="X: enter the FBA shipment ID"):
        required_fba_id("", "amazon_fr", "X")
    with pytest.raises(ShipmentError, match="should start with FBA"):
        required_fba_id("ABC12345", "amazon_uk", "X")
    order, *_ = big_order(db)
    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    assert 'pattern="[Ff][Bb][Aa][0-9A-Za-z]{5,17}"' in html and "required" in html.split('name="leg-0-fba"')[1].split(">")[0]


# ---------------------------------------------------------------- Asana: one task for the whole order


def calls(fake, key):
    return [data for k, data, _ in fake.calls if k == key]


def test_deposit_date_change_sends_calculated_ready_date_to_asana(logged_in, db, asana_on):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    data = order_form(supplier, [(orange, 100, "2.5")], lead_time_days="30")
    assert logged_in.post(f"/orders/{order.id}/submit", data=data, follow_redirects=False).status_code == 303
    asana_on.calls.clear()
    data["deposit_paid_date"] = "10/10/2026"
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    comments = calls(asana_on, "POST /tasks/task99/stories")
    assert len(comments) == 1
    assert "Expected ready: 09/11/2026" in comments[0]["text"]
    assert "estimated" not in comments[0]["text"]


def test_one_asana_task_follows_the_order_to_completion(logged_in, db, asana_on):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    forwarder = add_forwarder(db)
    asana_on.sections = [{"gid": "s1", "name": "Finding supplier"}, {"gid": "s2", "name": "In production"},
                         {"gid": "s3", "name": " ready for SHIPMENT "}, {"gid": "s4", "name": "Completed"}]
    order = start_order(logged_in, db, [(orange, 100)])
    assert calls(asana_on, "POST /sections/s1/addTask") == [{"task": "task99"}]

    # Submitted: a comment with the details; the task stays open and moves to In production.
    asana_on.calls.clear()
    logged_in.post(f"/orders/{order.id}/submit", data=order_form(
        supplier, [(orange, 100, "2.5")], lead_time_days="57", labelling_fee="10"))
    [comment] = asana_on.comments()
    for text in ["PO-2026-001 submitted and now in production (by Olivia Owner).", "Supplier: Ningbo Bags",
                 "Incoterm: FOB", "- BPB-2P-O × 100 at $2.50 = $250.00", "Labelling fee: $10.00",
                 "Total: $260.00 (USD)", "Expected ready: 01/12/2026", f"/orders/{order.id}"]:
        assert text in comment, text
    [update] = calls(asana_on, "PUT /tasks/task99")
    assert update["completed"] is False and "Shipments:\n- none yet" in update["notes"]
    assert calls(asana_on, "POST /sections/s2/addTask") == [{"task": "task99"}]
    assert fresh(db, order.id).asana_error is None

    # Ready for shipment: a short note.
    asana_on.calls.clear()
    logged_in.post(f"/orders/{order.id}/ready")
    assert asana_on.comments() == ["PO-2026-001 is ready for shipment (by Olivia Owner)."]
    # Shipments can't be dispatched before the order was ready; the helper dispatches on 05/10/2026.
    ready = fresh(db, order.id)
    ready.ready_at = datetime(2026, 10, 1, tzinfo=UTC)
    db.commit()
    assert calls(asana_on, "POST /sections/s3/addTask") == [{"task": "task99"}]

    # A shipment: every destination's details, and the description's Shipments section.
    asana_on.calls.clear()
    shipment_id = create(logged_in, fresh(db, order.id), {orange: 100}, forwarder_id=str(forwarder.id),
                         transport_mode="sea", vessel="Ever Given", voyage="025W", courier="ups", tracking="1Z1",
                         cartons=[(5, 60, 40, 40, 12)], address=AMAZON_ADDRESS)
    [comment] = asana_on.comments()
    for text in ["Shipment SH-2026-001 created (by Olivia Owner).", "Mode: Sea · Vessel: Ever Given / 025W · Dispatch: 05/10/2026",
                 "Destination 1: Amazon UK", "Address: Amazon BHX4, Plot 1 Hams Hall, Coleshill B46 1DL",
                 f"FBA shipment ID: {FBA_ID}", "Units: BPB-2P-O × 100", "Cartons: 5 (60.00 kg, 0.480 m³)",
                 "Tracking: 1Z1 (UPS)", "ETA: 04/12/2026"]:
        assert text in comment, text
    [update] = calls(asana_on, "PUT /tasks/task99")
    assert "Shipments:\n- SH-2026-001 (Booked): Amazon UK 100 units (booked, ETA 04/12/2026)" in update["notes"]

    # Changed: another comment (only when something changed).
    asana_on.calls.clear()
    from .test_shipments import legs_of, shipment_form
    data = shipment_form(fresh(db, order.id), {orange: 100}, courier="dpd", tracking="1Z1", address=AMAZON_ADDRESS,
                         cartons=[(5, 60, 40, 40, 12)], forwarder_id=str(forwarder.id), transport_mode="sea",
                         vessel="Ever Given", voyage="025W")
    data["leg-0-id"] = str(legs_of(db, shipment_id)[0].id)
    logged_in.post(f"/shipments/{shipment_id}/edit", data=data)
    [comment] = asana_on.comments()
    assert comment.startswith("Shipment SH-2026-001 updated (by Olivia Owner).") and "Tracking: 1Z1 (DPD)" in comment

    # Received, with the shortfall.
    asana_on.calls.clear()
    receive(logged_in, db, shipment_id, [98])
    assert asana_on.comments() == [
        "SH-2026-001 Amazon UK received (by Olivia Owner): 98 of 100 units. Shortfall: BPB-2P-O: 2 short."]

    # Completed: a summary, then the task is ticked off.
    asana_on.calls.clear()
    logged_in.post(f"/orders/{order.id}/complete")
    [comment] = asana_on.comments()
    assert comment.startswith("PO-2026-001 completed (by Olivia Owner).")
    assert "Ordered 100 units, total $260.00 (USD)." in comment and "1 shipment(s), 100 units shipped, 98 received." in comment
    [update] = calls(asana_on, "PUT /tasks/task99")
    assert update["completed"] is True
    assert calls(asana_on, "POST /sections/s4/addTask") == [{"task": "task99"}]
    order = fresh(db, order.id)
    assert "Asana task completed" in [a.message for a in order.activity]


def test_cancelling_never_ticks_the_task_off(logged_in, db, asana_on):
    orange, *_ = seed(db)
    asana_on.sections = [{"gid": "s5", "name": "Cancelled"}, {"gid": "s6", "name": "Done"}]
    order = start_order(logged_in, db, [(orange, 10)])
    asana_on.calls.clear()
    logged_in.post(f"/orders/{order.id}/cancel")
    assert asana_on.comments() == ["PO-2026-001: Finding supplier → Cancelled (by Olivia Owner)."]
    assert calls(asana_on, "PUT /tasks/task99")[-1]["completed"] is False
    assert calls(asana_on, "POST /sections/s5/addTask") == [{"task": "task99"}]  # its status's section, not Done
    assert not calls(asana_on, "POST /sections/s6/addTask")
    assert "Asana task completed" not in [a.message for a in fresh(db, order.id).activity]


def test_asana_comments_that_fail_wait_for_retry(logged_in, db, asana_on):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    asana_on.fail = {"POST /tasks/task99/stories"}
    page = unescape(logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 10, "1")])).text)
    assert "PO-2026-001 is now in production. Asana wasn't updated: Asana said 401: Not Authorized" in page
    order = fresh(db, order.id)
    assert order.status == "in_production" and len(asana.pending_comments(order)) == 1
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "1 update waiting to be sent to the task." in page and "Retry Asana" in page
    logged_in.post(f"/orders/{order.id}/ready")
    assert len(asana.pending_comments(fresh(db, order.id))) == 2
    assert fresh(db, order.id).status == "ready_for_shipment"  # Asana never blocks the order

    asana_on.fail = set()
    asana_on.calls.clear()
    page = unescape(logged_in.post(f"/orders/{order.id}/asana/retry").text)
    assert "Asana is up to date." in page and "Retry Asana" not in page
    comments = asana_on.comments()
    assert len(comments) == 2 and comments[0].startswith("PO-2026-001 submitted") and "ready for shipment" in comments[1]
    order = fresh(db, order.id)
    assert order.asana_pending is None and order.asana_error is None


def test_ddp_task_lists_its_deliveries(logged_in, db, asana_on):
    order, orange, _ = ddp_order(logged_in, db)
    [update] = calls(asana_on, "PUT /tasks/task99")
    assert "Deliveries (DDP, the supplier delivers):" in update["notes"]
    assert f"- Amazon UK, {FBA_ID} (on the way): BPB-2P-O × 60" in update["notes"]
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "2026-10-06", "ddp_eta": "2026-11-20"})
    asana_on.calls.clear()
    receive_delivery(logged_in, order, fresh(db, order.id).ddp_destinations[1], [40, 10])
    assert asana_on.comments() == ["PO-2026-001 (DDP) Private UK received (by Olivia Owner): 50 of 50 units."]
    assert "- Private UK (received): BPB-2P-O × 40, BPB-2P-O - Fr × 10" in calls(asana_on, "PUT /tasks/task99")[-1]["notes"]


def test_tasks_completed_by_the_old_submit_are_reopened(asana_on):
    asana_on.fail = {"PUT /tasks/bad"}
    assert asana.reopen_tasks(["t1", "bad", "t2"]) == (2, ["bad"])
    assert [(key, data) for key, data, _ in asana_on.calls] == [
        ("PUT /tasks/t1", {"completed": False}), ("PUT /tasks/bad", {"completed": False}), ("PUT /tasks/t2", {"completed": False})]

    # The migration does it once, for orders in production or ready for shipment.
    asana_on.fail, asana_on.calls = set(), []
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, status TEXT, asana_task_gid TEXT)")
        for row in [(1, "finding_supplier", "a"), (2, "in_production", "b"), (3, "ready_for_shipment", "c"),
                    (4, "completed", "d"), (5, "in_production", None)]:
            conn.exec_driver_sql("INSERT INTO purchase_orders VALUES (?, ?, ?)", row)
        load_migration("0014_fees_ddp_destinations.py").reopen_asana_tasks(conn)
    assert sorted(key for key, _, _ in asana_on.calls) == ["PUT /tasks/b", "PUT /tasks/c"]


def test_reopening_never_fails_without_asana():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        load_migration("0014_fees_ddp_destinations.py").reopen_asana_tasks(conn)  # not set up: nothing happens


def test_ddp_destination_model(db):
    order, orange, _ = big_order(db)
    destination = DdpDestination(destination="amazon_uk", fba_shipment_id=FBA_ID, amazon_status="CLOSED")
    order.ddp_destinations.append(destination)
    db.commit()
    assert destination.amazon_counts_it and not destination.received and not destination.needs_fba_id
    assert db.scalar(select(DdpDestination)).order_id == order.id
