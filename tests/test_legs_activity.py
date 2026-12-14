"""Permissions by role, the Ready for shipment rename, DDP delivery addresses, label notes,
the activity log, and shipments with several destination legs (PLAN.md sections 6, 8 and 9)."""
import importlib.util
from decimal import Decimal
from html import unescape
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select

from app.models import CompanyProfile, PurchaseOrder, Shipment, Sku
from app.services import amazon
from app.services.accounts import can
from app.services.permissions import PERMISSIONS
from app.services.activity import changes, order_changes, show
from app.services.addresses import address_problem, company_address
from app.services.labels import LABEL_HEADER, PACKAGING_NOTES, barcode_for, label_line, label_notes
from app.services.shipments import (
    CartonInput,
    LegInput,
    ShipmentError,
    carton_totals,
    check_legs,
    default_cartons,
    storage_units,
    transit_units,
)

from .test_orders import PNG, add_supplier, make_order, order_form, start_order
from .test_shipments import FBA_ID, STORE_ADDRESS, big_order, create, legs_of, receive, shipment_form
from .test_web import seed

AMAZON_UK = "Amazon BHX4\nPlot 1 Hams Hall\nColeshill B46 1DL"
AMAZON_FR = "Amazon ORY1\n1 rue de l'Entrepôt\n91090 Lisses"


def fresh(db, model, id_):
    db.expire_all()
    return db.get(model, id_)


# ---------------------------------------------------------------- permissions matrix

S, A, M, H, R = "super_admin", "admin", "inventory_manager", "hr", "read_only"
VIEWERS = {S, A, M, R}  # Overview, Stock, Orders, Shipments, Suppliers
# The agreed rules (Access Management), written out independently of app/services/permissions.py.
# Read-only (R) only ever views; HR (H) only has HR Management (and the Roles & permissions tab).
MATRIX = {
    "overview.view": VIEWERS, "stock.view": VIEWERS, "orders.view": VIEWERS, "shipments.view": VIEWERS,
    "suppliers.view": VIEWERS,
    "products.view": {S, A}, "products.edit": {S, A}, "products.map_listings": {S}, "products.archive": {S, A}, "products.image_override": {S}, "shipments.freight_paid_any_date": {S},
    "shipments.dispatch_before_ready": {S}, "orders.edit_ready_date": {S}, "access.edit_roles": {S}, "reports.ebay.delete_saved": {S},
    "products.amazon": {S}, "products.ebay": {S}, "reports.ebay.save": {S, A},
    "product_cost.view": {S, A, M}, "product_cost.edit": {S}, "product_cost.manual_edit": {S}, "amazon_ads.manage": {S},
    "orders.create": {S, A, M}, "orders.edit": {S, A, M}, "orders.submit": {S, A, M},
    "orders.edit_prices_after_submit": {S, A}, "orders.complete_shortfall": {S, A}, "orders.remove_attachments": {S, A},
    "orders.cancel": {S, A}, "orders.status_forward": {S, A},
    "orders.status_backward": {S}, "orders.status_override": {S}, "orders.delete": {S},
    "shipments.create": {S, A, M}, "shipments.edit": {S, A, M}, "shipments.receive": {S, A, M},
    "shipments.remove_attachments": {S, A}, "shipments.cancel": {S, A}, "shipments.delete": {S},
    "returns.view": {S, A}, "reports.pl.view": {S, A}, "reports.sales_traffic.view": {S, A}, "reports.inventory_health.view": {S, A, M},
    "reports.lost_damaged.view": {S, A}, "reports.advertising.view": {S, A}, "reports.search_brand.view": {S, A}, "reports.ranking.view": {S, A},
    "reports.returns_quality.view": {S, A}, "reports.listing_health.view": {S, A}, "reports.ebay.view": {S, A}, "reports.ebay.settings": {S}, "reports.ebay.costs": {S}, "product_costs.edit": {S}, "storage_costs.edit": {S},
    "shipments.status_backward": {S},
    "suppliers.edit": {S, A, M}, "suppliers.deactivate": {S, A}, "suppliers.delete": {S},
    "tags.view": {S, A, M}, "tags.edit": {S, A, M}, "tags.delete": {S},
    "templates.view": {S, A}, "templates.edit": {S},
    "hr.view": {S, A, H}, "payroll.view": {S, A, H},  # admins: read-only, masked
    "hr.manage": {S, H}, "hr.documents": {S, H}, "hr.reveal_sensitive": {S, H}, "hr.letters": {S, H},
    "payroll.manage": {S, H}, "payroll.approve": {S, H}, "hr.delete": {S},
    "support.view": {S, A, M}, "support.claims": {S, A, M}, "support.review": {S, A, M},
    "support.send": {S}, "support.autonomy": {S},  # the owner: sending replies, and the levels
    "support.connector": {S},  # allowing Claude's Carrier claims connector
    "expenses.view": {S}, "expenses.subscriptions.view": {S}, "expenses.subscriptions.edit": {S}, "expenses.purchases.view": {S}, "expenses.purchases.edit": {S}, "expenses.contractors.view": {S}, "expenses.contractors.edit": {S}, "expenses.loans.view": {S}, "expenses.loans.edit": {S}, "expenses.cards.view": {S}, "expenses.cards.edit": {S}, "expenses.export": {S}, "expenses.email": {S}, "expenses.connector": {S},  # Expenses: the owner only
    "hr.departments.edit": {S}, "hr.accountants.view": {S}, "hr.accountants.edit": {S},
    "access.view": {S, A, M, H, R}, "users.manage": {S, A}, "users.manage_super_admins": {S},
    "users.reset_passwords": {S},
    "settings.manage": {S}, "company.edit": {S}, "backups.view": {S},
}


def test_every_permission_is_in_the_matrix():
    assert set(PERMISSIONS) == set(MATRIX)


@pytest.mark.parametrize("permission", sorted(MATRIX))
def test_permissions_matrix(permission):
    assert PERMISSIONS[permission].roles == MATRIX[permission]
    for role in (S, A, M, H, R):
        assert can(SimpleNamespace(role=role), permission) is (role in MATRIX[permission])
    assert not can(None, permission)


def test_read_only_only_views_and_hr_only_has_hr():
    for name, permission in PERMISSIONS.items():
        if R in permission.roles:
            assert not permission.changes, name
        if H in permission.roles:
            assert name.split(".")[0] in ("hr", "payroll", "access"), name


# ---------------------------------------------------------------- Shipped -> Ready for shipment


def load_migration(name):
    path = Path(__file__).parents[1] / "migrations" / "versions" / name
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_migration_renames_shipped_to_ready_for_shipment():
    migration = load_migration("0013_legs_activity_ready.py")
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, status TEXT)")
        conn.exec_driver_sql(
            "CREATE TABLE activities (id INTEGER PRIMARY KEY, shipment_id INTEGER, from_status TEXT, to_status TEXT)"
        )
        for i, status in enumerate(["finding_supplier", "in_production", "shipped", "completed", "cancelled"], 1):
            conn.exec_driver_sql(f"INSERT INTO purchase_orders VALUES ({i}, '{status}')")
        conn.exec_driver_sql("INSERT INTO activities VALUES (1, NULL, 'in_production', 'shipped')")
        conn.exec_driver_sql("INSERT INTO activities VALUES (2, NULL, 'shipped', 'completed')")
        conn.exec_driver_sql("INSERT INTO activities VALUES (3, 7, 'booked', 'shipped')")  # a shipment's: kept
        for statement in migration.status_updates() + migration.activity_status_updates():
            conn.exec_driver_sql(statement)
        orders = [row[0] for row in conn.exec_driver_sql("SELECT status FROM purchase_orders ORDER BY id")]
        entries = list(conn.exec_driver_sql("SELECT from_status, to_status FROM activities ORDER BY id"))
    assert orders == ["finding_supplier", "in_production", "ready_for_shipment", "completed", "cancelled"]
    assert [tuple(e) for e in entries] == [
        ("in_production", "ready_for_shipment"), ("ready_for_shipment", "completed"), ("booked", "shipped")]


def test_ready_for_shipment_wording(logged_in, db):
    order, *_ = big_order(db)
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Ready for shipment" in page and "Create shipment" in page
    options = logged_in.get("/orders").text.split('name="status"')[1].split("</select>")[0]
    assert ">Ready for shipment</option>" in options and ">Shipped</option>" not in options


# ---------------------------------------------------------------- DDP delivery addresses


def test_address_problems():
    assert address_problem(AMAZON_UK, "amazon_uk") is None
    assert address_problem("Unit 2, Leeds ls11 5bz", "private_uk") is None  # any case, optional space
    assert address_problem(AMAZON_FR, "amazon_fr") is None
    assert address_problem("", "amazon_uk") == "Enter the full delivery address for Amazon UK."
    assert address_problem("Somewhere in Coleshill", "amazon_uk") == "The Amazon UK address needs a UK postcode."
    assert address_problem(AMAZON_UK, "amazon_fr") == "The Amazon FR address needs a French postcode (5 digits)."
    assert address_problem("x" * 1001 + " B46 1DL", "amazon_uk") == "The Amazon UK address is too long."
    profile = CompanyProfile(legal_name="Shopping Centre Limited", address="1 High Street", city="Coventry",
                             postcode="CV1 1AA", country="United Kingdom")
    assert company_address(profile) == "Shopping Centre Limited\n1 High Street\nCoventry\nCV1 1AA\nUnited Kingdom"
    assert company_address(None) == ""


# ---------------------------------------------------------------- label and packaging notes


def test_barcode_is_the_fnsku_unless_it_is_just_the_asin():
    amazon_label = Sku(seller_sku="R", asin="B0RED00001", fnsku="X002OJ4FTP", gtin="5061234567890", gtin_type="EAN")
    manufacturer = Sku(seller_sku="O", asin="B0FPGGGX47", fnsku="B0FPGGGX47", gtin="5061234567890", gtin_type="EAN")
    no_type = Sku(seller_sku="G", asin="B0G", fnsku=None, gtin="012345678905")
    nothing = Sku(seller_sku="N", asin="B0N", fnsku="B0N")
    assert barcode_for(amazon_label) == "FNSKU X002OJ4FTP"
    assert barcode_for(manufacturer) == "EAN 5061234567890"
    assert barcode_for(no_type) == "GTIN 012345678905"
    assert barcode_for(nothing) is None

    orange = Sku(seller_sku="BPB-2P-O", title="Grow Bags Orange 2 Pack, heavy duty fabric pots with handles for plants",
                 colour="Orange", size="45 Litres", asin="B0FPGGGX47", fnsku="B0FPGGGX47", gtin="5061234567890", gtin_type="EAN")
    assert label_line(orange) == "- BPB-2P-O · Grow Bags Orange 2 Pack, heavy duty fabric p… · Orange / 45 Litres · EAN 5061234567890"
    assert label_line(nothing) == "- N · barcode: ask us"
    assert label_notes([orange, amazon_label, orange]) == "\n".join([
        LABEL_HEADER, label_line(orange), label_line(amazon_label)])  # each SKU once


def test_move_to_production_prefills_label_and_packaging_notes(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    red.gtin, red.gtin_type, red.colour = "5061234567890", "EAN", "Red"
    red.listing_status = "active"  # so it can be ordered
    db.commit()
    order = start_order(logged_in, db, [(orange, 10), (red, 5)])
    html = unescape(logged_in.get(f"/orders/{order.id}/submit").text)
    assert PACKAGING_NOTES in html
    assert LABEL_HEADER + "\n- BPB-2P-O · Grow Bags Orange 2 Pack · barcode: ask us\n- BPB-2P-R · Grow Bags Red 2 Pack · Red · FNSKU X002OJ4FTP" in html
    assert "skuLabels" in html  # kept in step with the lines in the browser until edited

    # What's saved is what was in the boxes; a saved note isn't replaced.
    supplier = add_supplier(db)
    logged_in.post(f"/orders/{order.id}/submit", data=order_form(
        supplier, [(orange, 10, "1"), (red, 5, "1")], label_notes="Our own label notes", packaging_notes=PACKAGING_NOTES))
    order = fresh(db, PurchaseOrder, order.id)
    assert order.label_notes == "Our own label notes" and order.packaging_notes == PACKAGING_NOTES
    assert "Our own label notes" in unescape(logged_in.get(f"/orders/{order.id}/edit").text)


# ---------------------------------------------------------------- activity log


def test_changes_read_as_old_to_new():
    assert show(None) == "–" and show(Decimal("2.50")) == "2.5" and show(1500) == "1,500" and show(True) == "Yes"
    before = {"Currency": "USD", "Deposit": "30%", "Notes": None, "Line A": "10 units", "A units": 10}
    after = {"Currency": "CNY", "Deposit": "30%", "Notes": "Thicker", "Line A": "10 units", "A units": 10, "Line B": "5 units"}
    assert changes(before, after) == ["Currency: USD → CNY", "Notes: – → Thicker", "Line B added (5 units)"]
    assert changes({"X": 1}, {}) == ["X removed"]
    # Order lines: an added or removed line is one message; a kept line reports what changed on it.
    before = {"Line A": "10 units", "A units": 10, "A unit price": Decimal("2")}
    after = {"Line A": "12 units", "A units": 12, "A unit price": Decimal("2.00"),
             "Line B": "5 units", "B units": 5, "B unit price": Decimal("1")}
    assert order_changes(before, after) == ["A units: 10 → 12", "Line B added (5 units)"]
    assert order_changes(after, before) == ["A units: 12 → 10", "Line B removed"]


def test_order_activity_logs_who_changed_what(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)
    data = order_form(supplier, [(orange, 120, "2.5"), (orange_fr, 10, "3")], currency="CNY", order_date="2026-10-01",
                      expected_ready_date="2026-11-15", deposit_value="0", notes="Thicker fabric")
    response = logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    logged_in.post(f"/orders/{order.id}/attachments", files=[("attachments", ("label.png", PNG, "image/png"))])
    order = fresh(db, PurchaseOrder, order.id)
    messages = [(a.kind, a.message, a.user_name) for a in order.activity]
    for expected in [
        ("change", "Currency: USD → CNY", "Olivia Owner"),
        ("change", "Incoterm: – → FOB", "Olivia Owner"),
        ("change", "BPB-2P-O units: 100 → 120", "Olivia Owner"),
        ("change", "BPB-2P-O unit price: 2.00 → 2.50", "Olivia Owner"),
        ("change", "Line BPB-2P-O - Fr added (10 units)", "Olivia Owner"),
        ("change", "Notes: – → Thicker fabric", "Olivia Owner"),
        ("attachment", "Attached label.png", "Olivia Owner"),
    ]:
        assert expected in messages, expected
    assert not any("Order date" in m for _, m, _ in messages)  # unchanged values aren't logged
    assert all(a.created_at is not None for a in order.activity)

    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "Currency: USD → CNY" in page and "Attached label.png" in page and "Olivia Owner" in page
    assert page.index("Attached label.png") < page.index("Currency: USD → CNY")  # newest first


def test_new_order_and_stage_activity(logged_in, db):
    orange, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 10)])
    supplier = add_supplier(db)
    logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 10, "1")]))
    logged_in.post(f"/orders/{order.id}/ready")
    messages = [a.message for a in fresh(db, PurchaseOrder, order.id).activity]
    assert any(m.startswith("Order created: ") for m in messages)
    assert "Status: Finding supplier → In production" in messages
    assert "Status: In production → Ready for shipment" in messages
    assert any(m.startswith("No Asana task") for m in messages)  # Asana isn't set up in tests


def test_shipment_activity_logs_edits_and_receiving(logged_in, db):
    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60})
    leg = legs_of(db, shipment_id)[0]
    data = shipment_form(order, {orange: 50}, courier="ups", tracking="1Z999AA1", vessel="Ever Given")
    data["leg-0-id"] = str(leg.id)
    response = logged_in.post(f"/shipments/{shipment_id}/edit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    receive(logged_in, db, shipment_id, [48])
    shipment = fresh(db, Shipment, shipment_id)
    messages = [a.message for a in shipment.activity]
    for expected in [
        "Shipment SH-2026-001 created: Amazon UK (60 units)",
        "SH-2026-001: Vessel: – → Ever Given",
        "SH-2026-001: Leg 1 (Amazon UK) courier: – → UPS",
        "SH-2026-001: Leg 1 (Amazon UK) tracking: – → 1Z999AA1",
        "SH-2026-001: Leg 1 (Amazon UK) BPB-2P-O: 60 → 50",
        "SH-2026-001 Amazon UK received: 48 of 50 units (BPB-2P-O: 2 short)",
        "SH-2026-001: Booked → Received",
    ]:
        assert expected in messages, expected
    assert all(a.order_id == order.id for a in shipment.activity)  # also on the order's log
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "SH-2026-001: Leg 1 (Amazon UK) courier: – → UPS" in page


# ---------------------------------------------------------------- carton totals and leg limits


def test_carton_totals_and_defaults(db):
    groups = [CartonInput(3, Decimal(60), Decimal(40), Decimal(40), Decimal(12)),
              CartonInput(2, Decimal(50), Decimal(40), Decimal(30), Decimal("10.5")),
              CartonInput(1)]  # no size or weight: counted, nothing else
    totals = carton_totals(groups)
    assert totals.cartons == 6 and totals.weight_kg == Decimal("57.0") and totals.cbm == Decimal("0.408")
    assert carton_totals([]).cartons == 0

    order, orange, orange_fr = big_order(db)
    order.lines[1].units_per_carton, order.lines[1].carton_weight_kg = 10, 12  # same weight, no size
    cartons = default_cartons(order, {orange.id: 50, orange_fr.id: 20})
    assert [(c.cartons, c.length, c.weight_kg) for c in cartons] == [(3, 60, 12), (2, None, 12)]  # 50/20 rounds up


def test_legs_together_cant_ship_more_than_is_left(db):
    order, orange, orange_fr = big_order(db)
    box = [CartonInput(1, Decimal(60), Decimal(40), Decimal(40), Decimal(12))]  # every leg needs cartons
    uk = LegInput("amazon_uk", contents={orange.id: 60, orange_fr.id: 40}, cartons=box)
    private = LegInput("private_uk", contents={orange.id: 40}, cartons=box)
    check_legs(order, [uk, private])
    with pytest.raises(ShipmentError, match="BPB-2P-O: 101 units across the destinations is more than the 100 left"):
        check_legs(order, [uk, LegInput("private_uk", contents={orange.id: 41}, cartons=box)])
    with pytest.raises(ShipmentError, match="Destination 2 \\(Private UK\\): add at least one unit, or remove this destination."):
        check_legs(order, [uk, LegInput("private_uk", contents={orange.id: 0}, cartons=box)])
    with pytest.raises(ShipmentError, match="Destination 2 \\(Private UK\\): add its cartons"):
        check_legs(order, [uk, LegInput("private_uk", contents={orange.id: 40})])
    with pytest.raises(ShipmentError, match="Add at least one destination."):
        check_legs(order, [])
    with pytest.raises(ShipmentError, match="up to 10 destinations"):
        check_legs(order, [LegInput("amazon_uk", contents={orange.id: 1}, cartons=box)] * 11)
    # Units on received legs stay counted.
    with pytest.raises(ShipmentError, match="more than the 100 left"):
        check_legs(order, [private], locked={orange.id: 61})


def test_a_shipment_with_two_destinations(logged_in, db):
    order, orange, orange_fr = big_order(db)
    legs = [
        {"destination": "amazon_uk", "units": {orange: 60, orange_fr: 40}, "fba_shipment_id": FBA_ID, "leg_eta": "01/12/2026",
         "cartons": [(3, 60, 40, 40, 12), (2, 50, 40, 30, "10.5")], "courier": "dpd", "tracking": "DPD1 DPD2"},
        {"destination": "private_uk", "units": {orange: 40}, "cartons": [(2, 60, 40, 40, 12)], "leg_eta": "2026-12-20"},
    ]
    response = logged_in.post("/shipments/new", data=shipment_form(order, legs=legs), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    shipment_id = int(response.headers["location"].rsplit("/", 1)[1])
    shipment = fresh(db, Shipment, shipment_id)
    uk, private = shipment.legs
    assert (uk.destination, uk.total_units, uk.total_cartons, uk.total_weight, uk.total_cbm) == (
        "amazon_uk", 100, 5, Decimal("57"), Decimal("0.408"))
    assert (private.destination, private.total_units, private.total_cartons, private.address) == ("private_uk", 40, 2, STORE_ADDRESS)
    assert uk.eta.isoformat() == "2026-12-01" and private.eta.isoformat() == "2026-12-20"  # each destination its own
    assert [t.number for t in uk.tracking] == ["DPD1", "DPD2"] and private.tracking == []
    assert (shipment.total_units, shipment.total_cartons, shipment.total_weight, shipment.total_cbm) == (
        140, 7, Decimal("81"), Decimal("0.6"))
    assert shipment.destinations == ["Amazon UK", "Private UK"]
    assert fresh(db, PurchaseOrder, order.id).remaining_units == 0

    page = unescape(logged_in.get(f"/shipments/{shipment_id}").text)
    for text in ["Amazon UK", "Private UK", FBA_ID, "DPD1", "Coventry CV1 1AA", "0.408", "0.6"]:
        assert text in page, text
    html = unescape(logged_in.get("/shipments").text)
    assert "Amazon UK" in html and "Private UK" in html

    # Too much across the two destinations.
    legs[1]["units"] = {orange: 1}
    response = logged_in.post("/shipments/new", data=shipment_form(order, legs=legs))
    assert "BPB-2P-O: 61 units across the destinations is more than the 0 left to ship" in unescape(response.text)


# ---------------------------------------------------------------- per-leg transit and receiving


def test_each_leg_is_received_on_its_own(logged_in, db, as_admin, storage_on):
    order, orange, orange_fr = big_order(db)
    legs = [
        {"destination": "amazon_uk", "units": {orange: 60, orange_fr: 40}},
        {"destination": "private_uk", "units": {orange: 40}},
    ]
    response = logged_in.post("/shipments/new", data=shipment_form(order, legs=legs), follow_redirects=False)
    shipment_id = int(response.headers["location"].rsplit("/", 1)[1])
    # Only the Private UK leg is Transit; the Amazon one is in Amazon's own Inbound.
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 40, orange_fr.id: 0}

    # Private UK arrives first: into storage, out of transit; the shipment is 1 of 2 received.
    receive(logged_in, db, shipment_id, [40], leg=1)
    shipment = fresh(db, Shipment, shipment_id)
    assert [leg.status for leg in shipment.legs] == ["booked", "received"]
    assert shipment.status == "booked" and shipment.progress_label == "1 of 2 received"
    assert storage_units(db, [orange.id]) == {orange.id: 40}
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    assert "1 of 2 received" in logged_in.get("/shipments").text
    assert "data-all-planned" in logged_in.get(f"/orders/{order.id}").text  # every unit planned: it can be completed

    # Amazon's own status for the Amazon leg changes nothing here.
    uk = legs_of(db, shipment_id)[0]
    uk.fba_shipment_id, uk.amazon_status = FBA_ID, "IN_TRANSIT"
    db.commit()
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}

    # A received leg can't be edited, and stays counted against the order.
    data = shipment_form(order, legs=[{"destination": "amazon_uk", "units": {orange: 61, orange_fr: 40}, "id": uk.id}])
    response = logged_in.post(f"/shipments/{shipment_id}/edit", data=data)
    assert "BPB-2P-O: 101 units across the destinations is more than the 100 left" in unescape(response.text)
    response = as_admin.post(f"/shipments/{shipment_id}/cancel")  # super admins: test_shipment_status_dropdowns
    assert "Part of this shipment has been received, so it can't be cancelled." in unescape(response.text)
    assert fresh(db, Shipment, shipment_id).status == "booked"  # part received: not cancelled

    receive(logged_in, db, shipment_id, [60, 40], leg=0)
    shipment = fresh(db, Shipment, shipment_id)
    assert shipment.status == "received" and storage_units(db, [orange.id]) == {orange.id: 40}
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Every unit is planned on a shipment destination." in page


def test_fba_lookup_fills_the_fc_code_and_a_known_address(logged_in, db, monkeypatch):
    order, orange, orange_fr = big_order(db)
    first = create(logged_in, order, {orange: 10}, address=AMAZON_UK, fc_code="BHX4")
    assert legs_of(db, first)[0].address == AMAZON_UK

    def fetch(ids, marketplace):
        return {FBA_ID: amazon.InboundShipment(FBA_ID, "WORKING", "BHX4")} if marketplace == "UK" else {}

    monkeypatch.setattr(amazon, "fetch_inbound_details", fetch)
    found = logged_in.get("/shipments/fba-lookup", params={"fba_id": FBA_ID.lower(), "destination": "amazon_uk"}).json()
    assert found == {"fba_id": FBA_ID, "fc_code": "BHX4", "status": "WORKING", "address": AMAZON_UK,
                     "amazon_reference_id": None,
                     "reference_message": "Amazon reference unavailable. Enter it manually, or retry after the next Amazon sync."}
    response = logged_in.get("/shipments/fba-lookup", params={"fba_id": FBA_ID, "destination": "amazon_fr"})
    assert response.status_code == 404 and "doesn't know" in response.json()["error"]
    assert logged_in.get("/shipments/fba-lookup", params={"fba_id": "nope!"}).status_code == 400

    def broken(ids, marketplace):
        raise RuntimeError("403")

    monkeypatch.setattr(amazon, "fetch_inbound_details", broken)
    assert logged_in.get("/shipments/fba-lookup", params={"fba_id": FBA_ID}).status_code == 502


def test_super_admin_deletes_a_shipment_and_its_storage(logged_in, as_admin, db, storage_on):
    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 40}, destination="private_uk")
    receive(logged_in, db, shipment_id, [40])
    assert storage_units(db, [orange.id]) == {orange.id: 40}
    assert as_admin.post(f"/shipments/{shipment_id}/delete", data={"confirm": "SH-2026-001"}).status_code == 403
    logged_in.post(f"/shipments/{shipment_id}/delete", data={"confirm": "SH-2026-999"})  # wrong number
    assert fresh(db, Shipment, shipment_id) is not None
    page = unescape(logged_in.post(f"/shipments/{shipment_id}/delete", data={"confirm": "sh-2026-001"}).text)
    assert "Deleted SH-2026-001. 40 units were taken back out of storage." in page
    db.expire_all()
    assert db.scalar(select(Shipment)) is None and storage_units(db, [orange.id]) == {orange.id: 0}
    order = fresh(db, PurchaseOrder, order.id)
    assert order.shipped_units == 0
    assert any(a.message.startswith("Shipment SH-2026-001 deleted") for a in order.activity)
