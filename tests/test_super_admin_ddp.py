"""Super admin powers on orders, supplier permissions, DDP orders, currencies, the company
profile and SKU colour / size (PLAN.md sections 6, 8 and 9)."""
from datetime import timedelta
from html import unescape

from sqlalchemy import select

from app.models import CompanyProfile, PurchaseOrder, Shipment, StorageMovement, Supplier, User
from app.services import amazon, packing
from app.services.sales import local_today
from app.services.shipments import storage_units, transit_units
from app.services.orders import production_units

from .test_order_stages import asana_on  # noqa: F401  (fixture)
from .test_orders import add_supplier, make_order, order_form, start_order
from .test_shipments import FBA_ID, big_order, create, receive
from .test_web import seed


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


# ---------------------------------------------------------------- change status freely


def test_super_admin_can_move_an_order_to_any_status(logged_in, as_admin, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="completed")
    order.incoterm = "FOB"  # what In production needs: forward moves are checked
    db.commit()
    page = logged_in.get(f"/orders/{order.id}").text
    assert "status-dialog" in page and "Change status" in page
    for status in ("ready_for_shipment", "in_production", "finding_supplier"):
        logged_in.post(f"/orders/{order.id}/status", data={"status": status})
    order = fresh(db, order.id)
    assert order.status == "finding_supplier"
    assert [(h.from_status, h.to_status, h.user_name) for h in order.history] == [
        ("completed", "ready_for_shipment", "Olivia Owner"),
        ("ready_for_shipment", "in_production", "Olivia Owner"),
        ("in_production", "finding_supplier", "Olivia Owner"),
    ]
    # Nothing on the order is lost when it goes backwards.
    assert order.supplier_id == supplier.id and order.currency == "USD" and order.lines[0].unit_price == 2
    # Admins can change it too, but only forwards (or to Cancelled).
    page = as_admin.get(f"/orders/{order.id}").text
    options = page.split('id="order-status"')[1].split("</select>")[0]
    assert 'value="in_production"' in options and 'value="cancelled"' in options
    as_admin.post(f"/orders/{order.id}/status", data={"status": "in_production"})
    assert fresh(db, order.id).status == "in_production"
    options = as_admin.get(f"/orders/{order.id}").text.split('id="order-status"')[1].split("</select>")[0]
    assert 'value="finding_supplier"' not in options and 'value="completed"' in options
    assert as_admin.post(f"/orders/{order.id}/status", data={"status": "finding_supplier"}).status_code == 403
    assert fresh(db, order.id).status == "in_production"


# ---------------------------------------------------------------- delete with everything


def test_deleting_an_order_removes_shipments_and_asana_task_and_reverses_storage(logged_in, db, asana_on, storage_on):  # noqa: F811
    order, orange, orange_fr = big_order(db)
    order.asana_task_gid, order.asana_task_url = "task99", "https://app.asana.com/0/proj1/task99"
    db.commit()
    create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    receive(logged_in, db, private, [38])
    assert storage_units(db, [orange.id]) == {orange.id: 38}
    page = logged_in.get(f"/orders/{order.id}").text
    assert "SH-2026-001, SH-2026-002" in page and "Asana task" in page  # listed in the dialog

    asana_on.calls.clear()
    page = unescape(logged_in.post(f"/orders/{order.id}/delete", data={"confirm": order.po_number}).text)
    assert "Deleted PO-2026-001 and its 2 shipments. 38 units were taken back out of storage." in page
    assert [key for key, _, _ in asana_on.calls] == ["DELETE /tasks/task99"]
    db.expire_all()
    assert db.scalar(select(PurchaseOrder)) is None and db.scalar(select(Shipment)) is None
    assert storage_units(db, [orange.id]) == {orange.id: 0}  # stock stays right
    movements = db.scalars(select(StorageMovement).order_by(StorageMovement.id)).all()
    assert [(m.type, m.quantity, m.shipment_id, m.order_id) for m in movements] == [
        ("received", 38, None, None), ("adjust", -38, None, None)]
    assert movements[1].note == "Reversed: order PO-2026-001 deleted"


def test_asana_failure_still_deletes_the_order_with_a_warning(logged_in, db, asana_on):  # noqa: F811
    orange, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 10)])
    assert order.asana_task_gid == "task99"
    asana_on.fail = {"DELETE /tasks/"}
    page = unescape(logged_in.post(f"/orders/{order.id}/delete", data={"confirm": order.po_number}).text)
    assert "The Asana task wasn't deleted (Asana said 401: Not Authorized)." in page
    assert "Delete it yourself: https://app.asana.com/0/proj1/task99" in page
    db.expire_all()
    assert db.scalar(select(PurchaseOrder)) is None


# ---------------------------------------------------------------- supplier permissions


def test_supplier_permissions(logged_in, as_admin, as_manager, db):
    orange, *_ = seed(db)
    # Inventory managers: view, add and edit.
    assert as_manager.get("/suppliers").status_code == 200
    as_manager.post("/suppliers/new", data={"type": "forwarder", "name": "Fast Freight"})
    forwarder = db.scalar(select(Supplier).where(Supplier.name == "Fast Freight"))
    as_manager.post(f"/suppliers/{forwarder.id}/edit", data={"type": "forwarder", "name": "Fast Freight Ltd"})
    db.expire_all()
    assert db.get(Supplier, forwarder.id).name == "Fast Freight Ltd"
    html = as_manager.get("/suppliers").text
    assert "Deactivate" not in html and f"/suppliers/{forwarder.id}/delete" not in html
    assert as_manager.post(f"/suppliers/{forwarder.id}/active", data={"active": "false"}).status_code == 403
    assert as_manager.post(f"/suppliers/{forwarder.id}/delete").status_code == 403

    # Admins: also deactivate, but not delete.
    assert as_admin.post(f"/suppliers/{forwarder.id}/delete").status_code == 403
    as_admin.post(f"/suppliers/{forwarder.id}/active", data={"active": "false"})
    db.expire_all()
    assert not db.get(Supplier, forwarder.id).active

    # Super admins delete, unless an order or shipment uses it.
    used = add_supplier(db)
    make_order(db, used, orange, 5)
    used_id, forwarder_id = used.id, forwarder.id  # keep the ids: deleted objects can't be read again
    logged_in.post(f"/suppliers/{used_id}/delete")
    logged_in.post(f"/suppliers/{forwarder_id}/delete")
    db.expire_all()
    assert db.scalar(select(Supplier).where(Supplier.id == used_id)) is not None
    assert db.scalar(select(Supplier).where(Supplier.id == forwarder_id)) is None


def test_forwarders_on_shipments_cant_be_deleted(logged_in, db):
    order, orange, _ = big_order(db)
    forwarder = Supplier(type="forwarder", name="Fast Freight")
    db.add(forwarder)
    db.commit()
    create(logged_in, order, {orange: 10}, forwarder_id=str(forwarder.id))
    page = unescape(logged_in.post(f"/suppliers/{forwarder.id}/delete").text)
    assert "can't be deleted. Deactivate it instead." in page
    db.expire_all()
    assert db.get(Supplier, forwarder.id) is not None


# ---------------------------------------------------------------- DDP


AMAZON_ADDRESS = "Amazon BHX4\nPlot 1 Hams Hall\nColeshill B46 1DL"
STORE_ADDRESS = "Homiely storage\n1 High Street\nCoventry CV1 1AA"


def dest_fields(*destinations, keep=None) -> dict:
    """DDP delivery destinations as form fields: (destination, {sku: units}, address, fba[, id]).
    Carton details are required, so each SKU of a destination gets its own carton type (one carton
    of all its units) and the destination takes that carton. `keep`: an order whose received
    destinations' carton types are posted again (as the form does)."""
    data = {}
    types = {name: [] for name in ("key", "id", "sku", "length", "width", "height", "weight", "cartons", "upc")}
    if keep is not None:
        used = {c.carton_type_id for d in keep.ddp_destinations if d.received for c in d.contents}
        for row in packing.type_rows([t for t in keep.ddp_carton_types if t.id in used]):
            for name in types:
                types[name].append(row[name])
    for i, (destination, units, address, fba, *rest) in enumerate(destinations):
        prefix = f"dest-{i}-"
        data.update({prefix + "destination": destination, prefix + "address": address, prefix + "fba": fba,
                     prefix + "id": str(rest[0]) if rest else ""})
        kinds, counts = [], []
        for sku, n in units.items():
            if not n:
                continue
            key = f"n{i}x{sku.id}"
            for name, value in (("key", key), ("id", ""), ("sku", str(sku.id)), ("length", "50"), ("width", "40"),
                                ("height", "30"), ("weight", "10"), ("cartons", "1"), ("upc", str(n))):
                types[name].append(value)
            kinds.append(key)
            counts.append("1")
        data[prefix + "content-type"], data[prefix + "content-cartons"] = kinds, counts
    if types["key"]:
        data.update({f"ct-{name}": values for name, values in types.items()})
    return data


def ddp_order(client, db):
    """In production, DDP: Amazon UK 60 × BPB-2P-O and 30 × BPB-2P-O - Fr; Private UK 40 ×
    BPB-2P-O and 10 × BPB-2P-O - Fr (carton details are required, so every unit is placed)."""
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(client, db, [(orange, 100), (orange_fr, 40)])
    data = order_form(supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP",
                      line_uk=["60", ""], line_private=["40", "10"])
    data.update(dest_fields(("amazon_uk", {orange: 60, orange_fr: 30}, AMAZON_ADDRESS, FBA_ID),
                            ("private_uk", {orange: 40, orange_fr: 10}, STORE_ADDRESS, "")))
    response = client.post(f"/orders/{order.id}/submit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    return fresh(db, order.id), orange, orange_fr


def receive_delivery(client, order, destination, received):
    lines = destination.lines
    return client.post(f"/orders/{order.id}/deliveries/{destination.id}/receive",
                       data={"line_id": [str(line.id) for line in lines], "received": [str(n) for n in received]})


def test_ddp_orders_count_as_transit_once_ready_and_each_destination_is_received(logged_in, db, storage_on):
    order, orange, orange_fr = ddp_order(logged_in, db)
    assert order.incoterm == "DDP" and order.status == "in_production"
    assert production_units(db, [orange.id]) == {orange.id: 100}

    page = logged_in.get(f"/orders/{order.id}").text
    assert 'data-open="ready-dialog"' in page and 'name="ddp_eta"' in page
    logged_in.post(f"/orders/{order.id}/ready")  # dates missing
    assert fresh(db, order.id).status == "in_production"
    today = local_today()
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": today.isoformat(),
                                                     "ddp_eta": (today + timedelta(days=45)).isoformat()})
    order = fresh(db, order.id)
    assert order.status == "ready_for_shipment" and order.ddp_eta == today + timedelta(days=45)
    # The supplier delivers: no shipments to create; the units are on the way.
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Create shipment" not in page and "arrives in 45 days" in page
    # Transit: the Private UK destination's units (40 + 10). Amazon UK's 60 + 30 are for Amazon's
    # own Inbound; nothing is left in Production (the carton details place every unit).
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 40, orange_fr.id: 10}
    assert production_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}

    # Amazon's own status for the Amazon UK delivery changes nothing in our figures.
    uk, private = order.ddp_destinations
    uk.amazon_status = "RECEIVING"
    db.commit()
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 40, orange_fr.id: 10}  # unchanged

    # Private UK arrives: into storage (the units that came), out of transit.
    page = unescape(receive_delivery(logged_in, order, private, [38, 10]).text)
    assert "Private UK received. The units were added to storage. Shortfall: BPB-2P-O: 2 short." in page
    assert storage_units(db, [orange.id, orange_fr.id]) == {orange.id: 38, orange_fr.id: 10}
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    assert "already been received" in unescape(receive_delivery(logged_in, order, fresh(db, order.id).ddp_destinations[1], [40, 10]).text)
    page = logged_in.get(f"/orders/{order.id}").text
    assert "1 of 2 received" in page and "every destination" not in page

    receive_delivery(logged_in, order, fresh(db, order.id).ddp_destinations[0], [60, 30])
    assert storage_units(db, [orange.id]) == {orange.id: 38}  # Amazon units aren't ours to store
    # Completable once every unit is on a delivery destination (receiving isn't needed).
    from app.services.completion import completion_problems
    planned = not completion_problems(fresh(db, order.id))
    assert ("Every unit is on a delivery destination." in unescape(logged_in.get(f"/orders/{order.id}").text)) is planned

    # Every unit is on a destination (the carton details place them all): it completes.
    assert planned
    logged_in.post(f"/orders/{order.id}/complete")
    assert fresh(db, order.id).status == "completed"
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    assert storage_units(db, [orange.id, orange_fr.id]) == {orange.id: 38, orange_fr.id: 10}  # nothing added twice
    # Moving it back from Completed doesn't undo deliveries that really arrived.
    logged_in.post(f"/orders/{order.id}/status", data={"status": "ready_for_shipment"})
    assert storage_units(db, [orange.id]) == {orange.id: 38}


def test_ddp_deliveries_are_received_only_once_the_order_is_ready(logged_in, db):
    order, orange, _ = ddp_order(logged_in, db)
    page = unescape(receive_delivery(logged_in, order, order.ddp_destinations[0], [60]).text)
    assert "Mark the order ready for shipment first." in page
    assert fresh(db, order.id).ddp_destinations[0].received_at is None


def test_ddp_ship_dates_must_make_sense(logged_in, db):
    order, *_ = ddp_order(logged_in, db)
    today = local_today()
    page = unescape(logged_in.post(f"/orders/{order.id}/ready", data={
        "ddp_dispatch_date": today.isoformat(), "ddp_eta": (today - timedelta(days=1)).isoformat()}).text)
    assert "The ETA can't be before the dispatch date." in page
    assert fresh(db, order.id).status == "in_production"


def test_exw_asks_about_free_delivery_and_incoterm_is_required(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    response = logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 10, "1")], incoterm=""))
    assert response.status_code == 400 and "Choose an incoterm: EXW, FOB or DDP." in unescape(response.text)
    html = logged_in.get(f"/orders/{order.id}/submit").text
    for text in ["collect from the supplier and arrange freight", "delivers to the China port",
                 "delivers to our destination with duties paid", 'name="free_delivery"', 'name="customisation"']:
        assert text in unescape(html), text
    logged_in.post(f"/orders/{order.id}/submit", data=order_form(
        supplier, [(orange, 10, "1")], incoterm="EXW", free_delivery="yes", customisation="Logo on the bag"))
    order = fresh(db, order.id)
    assert order.incoterm == "EXW" and order.free_delivery_to_forwarder is True and order.customisation == "Logo on the bag"
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "Free delivery to our freight forwarder in China:" in page and "Logo on the bag" in page


# ---------------------------------------------------------------- currency


def test_usd_is_the_default_currency_and_prices_show_their_symbol(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get("/orders/new").text
    assert "Target unit price (USD)" in html and ">$</span>" in html
    order = start_order(logged_in, db, [(orange, 10)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    assert '<option value="USD" selected' in html  # still editable
    assert "data-currency-symbol" in html and 'name="deposit_type"' in html and "data-deposit-unit" not in html and "symbolsUpdate" in html
    add_supplier(db)
    logged_in.post(f"/orders/{order.id}/submit", data=order_form(
        db.scalar(select(Supplier)), [(orange, 10, "1.5")], currency="CNY"))
    assert "¥15.00" in logged_in.get("/orders").text  # lists show the symbol too


# ---------------------------------------------------------------- company profile


def test_company_profile_fills_the_agreement(logged_in, as_admin, db):
    order = make_order(db, add_supplier(db), seed(db)[0], 10)
    order.incoterm = "EXW"
    db.commit()
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    company_check = page.split("Company profile (the Buyer)")[0].rsplit("data-check=", 1)[1]
    assert company_check.startswith('"missing"')  # on the Supplier Agreement checklist
    assert 'id="company"' in logged_in.get("/settings").text
    assert 'id="company"' not in as_admin.get("/settings").text
    data = {"legal_name": "Shopping Centre Limited", "trading_name": "Homiely", "company_number": "12345678",
            "vat_number": "GB123456789", "address": "1 High Street", "city": "Coventry", "postcode": "CV1 1AA",
            "country": "United Kingdom", "email": "contact@homiely.com", "signatory_name": "Sam Owner",
            "signatory_title": "Director"}
    assert as_admin.post("/settings/company", data=data).status_code == 403
    logged_in.post("/settings/company", data=data)
    profile = db.get(CompanyProfile, 1)
    assert profile.complete and profile.legal_name == "Shopping Centre Limited"
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert page.split("Company profile (the Buyer)")[0].rsplit("data-check=", 1)[1].startswith('"ok"')


# ---------------------------------------------------------------- colour and size


def test_catalog_colour_and_size():
    uk = amazon.MARKETPLACES["UK"].marketplace_id
    item = {
        "asin": "B0CHILD001",
        "attributes": {
            "color": [{"value": "Orange", "marketplace_id": uk}],
            "size": [{"value": "Couleur", "marketplace_id": "A13V1IB3VIYZZH"}, {"value": "45 Litres", "marketplace_id": uk}],
        },
    }
    info = amazon.parse_catalog_item(item, "UK")
    assert info.colour == "Orange" and info.size == "45 Litres"
    assert amazon.parse_catalog_item({"asin": "B0X"}, "UK").colour is None


def test_order_lines_take_colour_size_and_material_from_the_sku(logged_in, db):
    orange, *_ = seed(db)
    orange.colour, orange.size, orange.material = "Orange", "45 Litres", "Felt"
    order = make_order(db, add_supplier(db), orange, 10)
    form = logged_in.get(f"/orders/{order.id}/edit").text
    for name, value in (("line_colour", "Orange"), ("line_size", "45 Litres"), ("line_material", "Felt")):
        assert f'name="{name}" value="{value}"' in form, name


def test_assignee_dropdown_only_active_users(logged_in, db):
    seed(db)
    db.add(User(email="gone@example.com", name="Gone Person", role="admin", password_hash="x", is_active=False))
    db.commit()
    assert "Gone Person" not in logged_in.get("/orders/new").text
