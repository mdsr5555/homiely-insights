"""Per-line target prices, forward status changes and test overrides, UK dates and date rules,
the platform fee as % or amount, one-time form tokens against double submits, per-leg ETAs,
required cartons and remaining-units pre-fill (PLAN.md sections 6 and 9)."""
import importlib.util
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from html import unescape
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select

from app.models import PurchaseOrder, Shipment, Supplier, User
from app.services import dates
from app.services.orders import forward_path, orders_for_sku, production_problems, production_units
from app.services.shipments import storage_units, transit_units
from scripts.find_duplicate_orders import find_duplicates

from .test_orders import add_supplier, make_order, new_order_form, order_form, owner, start_order
from .test_shipments import big_order, create, legs_of, receive, shipment_form
from .test_web import seed


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def load_migration(name):
    path = Path(__file__).parents[1] / "migrations" / "versions" / name
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


# ---------------------------------------------------------------- target prices per line


def test_target_prices_are_per_line(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 100), (orange_fr, 40)], line_target=["2.75", ""])
    order = fresh(db, order.id)
    assert [line.target_unit_price for line in order.lines] == [Decimal("2.75"), None]
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "Target unit price" in page and "$2.75" in page

    # The short Edit form keeps them per line; clearing one clears it.
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'name="line_target" value="2.75"' in html
    logged_in.post(f"/orders/{order.id}/edit-new", data=new_order_form(owner(db), [(orange, 100), (orange_fr, 40)],
                                                                      line_target=["", "3"]))
    assert [line.target_unit_price for line in fresh(db, order.id).lines] == [None, Decimal("3")]

    # Shown next to the agreed price on the production form, and kept when submitting.
    html = unescape(logged_in.get(f"/orders/{order.id}/submit").text)
    assert "Target $3" in html
    response = logged_in.post(f"/orders/{order.id}/submit", data=order_form(
        add_supplier(db), [(orange, 100, "2.5"), (orange_fr, 40, "2.9")]), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    assert [line.target_unit_price for line in fresh(db, order.id).lines] == [None, Decimal("3")]

    response = logged_in.post("/orders/new", data=new_order_form(owner(db), [(orange, 1)], line_target=["-1"]))
    assert "Line 1: target unit price can't be negative." in unescape(response.text)


def test_migration_moves_target_prices_onto_lines():
    migration = load_migration("0015_targets_test_orders_tokens.py")
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, target_unit_price NUMERIC)")
        conn.exec_driver_sql("CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, order_id INTEGER, target_unit_price NUMERIC)")
        conn.exec_driver_sql("INSERT INTO purchase_orders VALUES (1, 2.75), (2, NULL)")
        conn.exec_driver_sql("INSERT INTO purchase_order_lines VALUES (1, 1, NULL), (2, 1, NULL), (3, 2, NULL)")
        for statement in migration.target_price_updates():
            conn.exec_driver_sql(statement)
        rows = [tuple(r) for r in conn.exec_driver_sql("SELECT id, target_unit_price FROM purchase_order_lines ORDER BY id")]
    assert rows == [(1, 2.75), (2, 2.75), (3, None)]


# ---------------------------------------------------------------- Change status: forward moves are checked


def test_forward_status_changes_go_through_the_normal_checks(logged_in, db):
    orange, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 10)])
    assert forward_path("finding_supplier", "completed") == ["in_production", "ready_for_shipment", "completed"]
    assert forward_path("completed", "in_production") == []

    # Finding supplier -> In production opens the production form instead.
    response = logged_in.post(f"/orders/{order.id}/status", data={"status": "in_production"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/orders/{order.id}/submit"
    page = unescape(logged_in.get(f"/orders/{order.id}/submit").text)
    assert "fill in the production form: it needs a supplier, an order date, a currency, an incoterm" in page
    assert fresh(db, order.id).status == "finding_supplier"
    # Jumping straight to Completed stops at the same place.
    response = logged_in.post(f"/orders/{order.id}/status", data={"status": "completed"}, follow_redirects=False)
    assert response.headers["location"] == f"/orders/{order.id}/submit"

    # With everything filled in (e.g. moved back earlier), it can move on.
    order = fresh(db, order.id)
    order.supplier_id, order.order_date, order.currency, order.incoterm = add_supplier(db).id, date(2026, 10, 1), "USD", "FOB"
    order.lines[0].unit_price = Decimal("2")
    db.commit()
    assert production_problems(fresh(db, order.id)) == []
    logged_in.post(f"/orders/{order.id}/status", data={"status": "ready_for_shipment"})
    order = fresh(db, order.id)
    assert order.status == "ready_for_shipment" and order.ready_at is not None and not order.is_test


def test_ddp_forward_change_opens_the_ready_dialog(logged_in, db):
    from .test_super_admin_ddp import ddp_order

    order, *_ = ddp_order(logged_in, db)
    response = logged_in.post(f"/orders/{order.id}/status", data={"status": "ready_for_shipment"}, follow_redirects=False)
    assert response.headers["location"] == f"/orders/{order.id}?open=ready-dialog"
    page = unescape(logged_in.get(response.headers["location"]).text)
    assert "A DDP order needs the dispatch date and ETA" in page and 'getElementById("ready-dialog")' in page
    assert fresh(db, order.id).status == "in_production"


def test_override_for_testing_needs_a_reason_and_makes_a_test_order(logged_in, as_admin, db):
    orange, *_ = seed(db)
    tick_order = start_order(logged_in, db, [(orange, 10)])
    order_id = tick_order.id
    page = logged_in.get(f"/orders/{order_id}").text
    assert 'name="override"' in page and 'name="justification"' in page
    assert 'name="override"' not in as_admin.get(f"/orders/{order_id}").text  # super admins only

    page = unescape(logged_in.post(f"/orders/{order_id}/status", data={
        "status": "ready_for_shipment", "override": "1", "justification": "test"}).text)
    assert "write why (at least 10 characters)" in page and fresh(db, order_id).status == "finding_supplier"
    assert as_admin.post(f"/orders/{order_id}/status", data={
        "status": "in_production", "override": "1", "justification": "Trying the shipment screens"}).status_code == 403

    logged_in.post(f"/orders/{order_id}/status", data={
        "status": "ready_for_shipment", "override": "1", "justification": "Trying the shipment screens"})
    order = fresh(db, order_id)
    assert order.status == "ready_for_shipment" and order.is_test and order.test_reason == "Trying the shipment screens"
    assert order.supplier_id is None and order.currency is None  # nothing was filled in
    messages = [a.message for a in order.activity]
    assert "Override for testing (Finding supplier → Ready for shipment): Trying the shipment screens" in messages

    # Every page copes with the missing details.
    page = unescape(logged_in.get(f"/orders/{order_id}").text)
    assert "TEST" in page and "Test order." in page and "Why: Trying the shipment screens" in page
    assert 'href="#agreement"' not in page
    assert logged_in.get(f"/orders/{order_id}/agreement/preview").status_code == 404
    assert "TEST" in logged_in.get("/orders").text
    assert logged_in.get(f"/orders/{order_id}/edit").status_code == 200
    assert logged_in.get(f"/skus/{orange.id}").status_code == 200
    assert logged_in.get("/stock").status_code == 200 and logged_in.get("/").status_code == 200


def test_test_orders_are_left_out_of_every_figure(logged_in, db, storage_on):
    order, orange, orange_fr = big_order(db)  # 100 + 40 units, ready for shipment
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    create(logged_in, order, {orange: 60}, destination="private_uk")  # on its way: Transit
    receive(logged_in, db, private, [40])
    assert storage_units(db, [orange.id]) == {orange.id: 40} and transit_units(db, [orange.id])[orange.id] == 60
    assert production_units(db, [orange_fr.id]) == {orange_fr.id: 40}
    assert orders_for_sku(db, orange.id)

    order = fresh(db, order.id)
    order.is_test = True
    db.commit()
    assert storage_units(db, [orange.id]) == {orange.id: 0}
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    assert production_units(db, [orange_fr.id]) == {orange_fr.id: 0}
    assert orders_for_sku(db, orange.id) == []
    on_the_way = logged_in.get(f"/skus/{orange.id}").text.split('id="on-the-way"')[1].split("</section>")[0]
    assert "SH-2026-002" not in on_the_way


# ---------------------------------------------------------------- dates


def test_uk_dates():
    assert dates.parse("05/10/2026", "x") == date(2026, 10, 5)
    assert dates.parse("5/1/2027", "x") == date(2027, 1, 5)
    assert dates.parse("2026-10-05", "x") == date(2026, 10, 5)  # older pages and scripts
    assert dates.parse(" ", "x") is None
    with pytest.raises(dates.DateError, match="Please enter the order date \\(DD/MM/YYYY\\)."):
        dates.parse("", "order date", required=True)
    with pytest.raises(dates.DateError, match="The ETA must be a date like 25/12/2026 \\(DD/MM/YYYY\\)."):
        dates.parse("12/25", "ETA")
    with pytest.raises(dates.DateError, match="isn't a real date"):
        dates.parse("30/02/2027", "ETA")
    assert dates.fmt(date(2026, 1, 2)) == "02/01/2026" and dates.fmt(None) == ""


def test_dates_show_as_dd_mm_yyyy_and_follow_the_rules(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    submit = f"/orders/{order.id}/submit"
    html = logged_in.get(submit).text
    assert html.count('placeholder="DD/MM/YYYY"') >= 3 and html.count("data-date-open tabindex") >= 3
    assert 'name="expected_ready_date"' not in html
    for fields, message in [
        ({"order_date": "05/10/2026", "deposit_paid_date": "04/10/2026"}, "The deposit paid date can't be before the order date."),
        ({"order_date": "5 October"}, "The order date must be a date like 25/12/2026 (DD/MM/YYYY)."),
    ]:
        response = logged_in.post(submit, data=order_form(supplier, [(orange, 10, "1")], **fields))
        assert response.status_code == 400 and message in unescape(response.text), message
    created = dates.fmt(fresh(db, order.id).created_at)
    response = logged_in.post(submit, data=order_form(supplier, [(orange, 10, "1")], order_date=created,
                                                       lead_time_days="30"), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    page = logged_in.get(f"/orders/{order.id}").text
    assert dates.fmt(fresh(db, order.id).expected_ready_date) in page and created in page


def test_dispatch_not_before_the_order_was_ready(logged_in, as_admin, as_manager, db):
    order, orange, _ = big_order(db)
    order.ready_at = datetime(2026, 10, 7, 9, 0, tzinfo=UTC)
    db.commit()
    for client in (as_manager, as_admin):  # everyone but super admins keeps the rule
        response = client.post("/shipments/new", data=shipment_form(order, {orange: 10}, dispatch_date="06/10/2026"))
        assert "The dispatch date can't be before 07/10/2026, when PO-2026-001 was marked ready for shipment." in unescape(response.text)
        assert 'const readyOn = "07/10/2026"' in client.get(f"/shipments/new?order_id={order.id}").text
    create(as_manager, order, {orange: 10}, dispatch_date="07/10/2026")
    # Super admins may dispatch earlier: allowed, and logged.
    assert 'const readyOn = ""' in logged_in.get(f"/shipments/new?order_id={order.id}").text
    shipment_id = create(logged_in, order, {orange: 10}, dispatch_date="06/10/2026")
    db.expire_all()
    shipment = db.get(Shipment, shipment_id)
    assert shipment.dispatch_date == date(2026, 10, 6)
    assert any("dispatch date 06/10/2026, before PO-2026-001 was marked ready for shipment (07/10/2026): super admin override"
               in a.message for a in shipment.order.activity)


def test_super_admins_change_the_ready_for_shipment_date(logged_in, as_admin, db):
    order, orange, _ = big_order(db)
    order.ready_at = datetime(2026, 10, 7, 9, 0, tzinfo=UTC)
    order.order_date = date(2026, 10, 1)
    db.commit()
    page = logged_in.get(f"/orders/{order.id}").text
    assert "data-ready-date-edit" in page and 'action="/orders/%d/ready-date"' % order.id in page
    admin_page = as_admin.get(f"/orders/{order.id}").text
    assert "data-ready-for-shipment" in admin_page and "data-ready-date-edit" not in admin_page  # seen, not changed
    assert as_admin.post(f"/orders/{order.id}/ready-date", data={"ready_date": "03/10/2026"}, follow_redirects=False).status_code == 403
    for value, message in [("30/09/2026", "can't be before the order date (01/10/2026)"), ("01/01/2999", "can't be in the future"),
                           ("soon", "ready for shipment date")]:
        page = unescape(logged_in.post(f"/orders/{order.id}/ready-date", data={"ready_date": value}).text)
        assert message in page, value
    db.expire_all()
    assert dates.local_date(db.get(PurchaseOrder, order.id).ready_at) == date(2026, 10, 7)
    response = logged_in.post(f"/orders/{order.id}/ready-date", data={"ready_date": "03/10/2026"}, follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert dates.local_date(order.ready_at) == date(2026, 10, 3)
    assert any(a.message == "Ready for shipment date changed from 07/10/2026 to 03/10/2026 (super admin)" and a.user_name == "Olivia Owner"
               for a in order.activity)
    # Everyone's dispatch check follows the new date.
    create(logged_in, order, {orange: 10}, dispatch_date="03/10/2026")


# ---------------------------------------------------------------- platform fee as % or amount


def test_platform_fee_as_a_percent_of_the_goods(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    submit = f"/orders/{order.id}/submit"
    html = logged_in.get(submit).text
    assert 'name="platform_fee_type"' in html and 'id="breakdown-platform"' in html
    response = logged_in.post(submit, data=order_form(supplier, [(orange, 100, "2.50")], platform_fee="101",
                                                       platform_fee_type="percent"))
    assert "The platform fee can't be more than 100% of the goods." in unescape(response.text)
    response = logged_in.post(submit, data=order_form(supplier, [(orange, 100, "2.50")], platform_fee="2",
                                                       platform_fee_type="percent", labelling_fee="10"), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    # Goods 250; 2% = 5; + labelling 10 = 265; deposit 30% of 265.
    assert order.platform_fee_type == "percent" and order.platform_fee_amount == Decimal("5.00")
    assert order.total_value == Decimal("265.00") and order.deposit_amount == Decimal("79.50")
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "Platform fee (2% of the goods)" in page and "$5.00" in page and "$265.00" in page and "Platform fee: – → 2%" not in page
    # Back to an amount.
    logged_in.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2.50")], platform_fee="7",
                                                               platform_fee_type="amount", labelling_fee="10"))
    order = fresh(db, order.id)
    assert order.platform_fee_amount == Decimal("7") and order.total_value == Decimal("267.00")
    assert "Platform fee: 2% → 7.00" in [a.message for a in order.activity]


# ---------------------------------------------------------------- DDP form behaviour


def test_ddp_rows_follow_the_rules_in_the_browser(logged_in, db):
    from .test_super_admin_ddp import ddp_order

    order, *_ = ddp_order(logged_in, db)
    html = logged_in.get(f"/orders/{order.id}/edit").text
    # Amazon clears the address, Private UK re-fills ours; new rows start with what's left;
    # units over the order are flagged as you type (and refused by the server).
    assert 'address.value = select.value === "private_uk" ? ourAddress : "";' in html
    assert "function orderedBySku()" in html and 'id="ddp-limit"' in html
    assert "A new destination starts with what's left" in html


# ---------------------------------------------------------------- double submits


def test_a_double_click_makes_one_order(logged_in, as_admin, db):
    orange, *_ = seed(db)
    data = new_order_form(owner(db), [(orange, 10)], form_token="tok-new-1")
    first = logged_in.post("/orders/new", data=data, follow_redirects=False)
    second = logged_in.post("/orders/new", data=data, follow_redirects=False)
    assert first.status_code == second.status_code == 303
    assert second.headers["location"] == first.headers["location"]  # the original result
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1
    assert "That form was sent twice; it was only saved once." in unescape(logged_in.get(second.headers["location"]).text)
    # Someone else re-using the token gets nothing made.
    assert as_admin.post("/orders/new", data=data, follow_redirects=False).headers["location"] == "/"
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1
    # A new form (new token) makes a new order; no token works as before.
    logged_in.post("/orders/new", data=new_order_form(owner(db), [(orange, 10)], form_token="tok-new-2"))
    logged_in.post("/orders/new", data=new_order_form(owner(db), [(orange, 10)]))
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 3
    assert 'name="form_token"' in logged_in.get("/orders/new").text


def test_a_form_with_a_mistake_can_be_sent_again_with_the_same_token(logged_in, db):
    orange, *_ = seed(db)
    bad = new_order_form(None, [(orange, 10)], form_token="tok-retry")
    assert logged_in.post("/orders/new", data=bad).status_code == 400
    good = new_order_form(owner(db), [(orange, 10)], form_token="tok-retry")
    assert logged_in.post("/orders/new", data=good, follow_redirects=False).status_code == 303
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1


def test_submitting_the_production_form_twice_updates_the_same_order(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    data = order_form(supplier, [(orange, 10, "1")], form_token="tok-submit")
    first = logged_in.post(f"/orders/{order.id}/submit", data=data, follow_redirects=False)
    second = logged_in.post(f"/orders/{order.id}/submit", data=data, follow_redirects=False)
    assert first.headers["location"] == second.headers["location"] == f"/orders/{order.id}"  # no 403, no new order
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1
    assert fresh(db, order.id).status == "in_production"


def test_double_submits_of_shipments_suppliers_invites_and_receiving(logged_in, db):
    order, orange, _ = big_order(db)
    data = shipment_form(order, {orange: 10}, form_token="tok-ship")
    first = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    second = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert first.headers["location"] == second.headers["location"]
    assert db.scalar(select(func.count()).select_from(Shipment)) == 1
    shipment_id = int(first.headers["location"].rsplit("/", 1)[1])

    leg = legs_of(db, shipment_id)[0]
    received = {"line_id": [str(line.id) for line in leg.lines], "received": ["10"], "form_token": "tok-recv"}
    logged_in.post(f"/shipments/{shipment_id}/legs/{leg.id}/receive", data=received)
    page = unescape(logged_in.post(f"/shipments/{shipment_id}/legs/{leg.id}/receive", data=received).text)
    assert "only saved once" in page and "already been received" not in page

    for _ in range(2):
        logged_in.post("/suppliers/new", data={"type": "goods", "name": "Twice Co", "form_token": "tok-supp"})
    assert db.scalar(select(func.count()).select_from(Supplier).where(Supplier.name == "Twice Co")) == 1

    invite = {"name": "Nia New", "email": "nia@example.com", "role": "inventory_manager", "form_token": "tok-invite"}
    logged_in.post("/access/users/invite", data=invite)
    page = unescape(logged_in.post("/access/users/invite", data=invite).text)
    assert "already" not in page.split("only saved once")[0][-200:]  # no "already exists" error
    assert db.scalar(select(func.count()).select_from(User).where(User.email == "nia@example.com")) == 1


def test_forms_disable_their_buttons_after_the_first_click(logged_in, db):
    html = logged_in.get("/orders/new").text
    assert "form.dataset.sending" in html and "data-spinner" in html


def test_find_duplicate_orders():
    t0 = datetime(2026, 10, 5, 10, 0, tzinfo=UTC)

    def order(id_, minutes, user=1, lines=((5, 10),)):
        return SimpleNamespace(id=id_, created_by=user, created_at=t0 + timedelta(minutes=minutes),
                               lines=[SimpleNamespace(sku_id=s, units=u) for s, u in lines])

    orders = [order(1, 0), order(2, 0.1), order(3, 30), order(4, 0.2, user=2), order(5, 0.3, lines=((5, 11),))]
    assert [[o.id for o in g] for g in find_duplicates(orders, minutes=10)] == [[1, 2]]
    assert [[o.id for o in g] for g in find_duplicates(orders, minutes=60)] == [[1, 2, 3]]


# ---------------------------------------------------------------- shipments: ETAs, cartons, pre-fill


def test_each_destination_has_its_own_eta(logged_in, db):
    order, orange, orange_fr = big_order(db)
    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    assert 'name="eta"' not in html and 'name="leg-0-eta"' in html and 'name="leg-1-eta"' in html
    legs = [
        {"destination": "amazon_uk", "units": {orange: 60}, "leg_eta": "01/12/2026"},
        {"destination": "private_uk", "units": {orange: 40}, "leg_eta": "20/12/2026"},
    ]
    response = logged_in.post("/shipments/new", data=shipment_form(order, legs=legs), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    shipment = db.scalar(select(Shipment))
    assert [leg.eta for leg in shipment.legs] == [date(2026, 12, 1), date(2026, 12, 20)]
    assert shipment.eta == date(2026, 12, 1) and shipment.eta_range == (date(2026, 12, 1), date(2026, 12, 20))
    html = logged_in.get("/shipments").text
    assert "ETA 01/12/2026" in html and "ETA 20/12/2026" in html


def test_new_shipments_prefill_what_is_left(logged_in, db):
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 50, orange_fr: 40})  # Amazon UK: 50 of the planned 60
    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    # What's left: 50 of BPB-2P-O (2 cartons of 20 and 1 of 10), none of BPB-2P-O - Fr. Amazon UK
    # gets the 10 left of its plan (the carton of 10), Private UK its 40 (2 cartons of 20).
    assert f'name="ship-{orange.id}" value="50"' in html and f'name="ship-{orange_fr.id}" value="0"' in html
    assert 'name="leg-0-content-cartons" value="1"' in html and 'name="leg-1-content-cartons" value="2"' in html
    assert "addContent(leg, true)" in html  # destinations added here start with the cartons still left


def test_order_without_a_plan_prefills_one_destination_with_everything_left(logged_in, db):
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 70, status="ready_for_shipment")
    html = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    assert f'name="ship-{orange.id}" value="70"' in html and 'name="leg-1-' not in html.split('id="leg-template"')[0]
