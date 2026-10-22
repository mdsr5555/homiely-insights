"""Suppliers, purchase orders and their place on the Stock tab (PLAN.md sections 6 and 9)."""
import re
from datetime import date
from decimal import Decimal
from html import unescape

import pytest
from sqlalchemy import select

from app.models import PurchaseOrder, PurchaseOrderAttachment, PurchaseOrderLine, Supplier, User
from app.services.orders import (
    LineForm,
    OrderError,
    check_attachment,
    format_po_number,
    next_po_number,
    parse_lines,
    plain_number,
    production_units,
    split_problem,
)
from app.services.sales import local_today

from .test_web import seed, tick

PDF = b"%PDF-1.4\n% a tiny test file\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20


# ---------------------------------------------------------------- pure checks


def test_po_number_format():
    assert format_po_number(2026, 7) == "PO-2026-007"
    assert format_po_number(2026, 1234) == "PO-2026-1234"


def test_po_numbers_are_sequential_per_year(db):
    supplier = Supplier(type="goods", name="Ningbo Bags")
    db.add(supplier)
    db.flush()
    for year, seq in [(2026, 1), (2026, 2), (2025, 5)]:
        db.add(PurchaseOrder(po_number=format_po_number(year, seq), year=year, seq=seq,
                             supplier_id=supplier.id, order_date=date(year, 3, 1), currency="USD"))
    db.commit()
    assert next_po_number(db, 2026) == (3, "PO-2026-003")
    assert next_po_number(db, 2025) == (6, "PO-2025-006")
    assert next_po_number(db, 2027) == (1, "PO-2027-001")  # a new year starts again at 001


def test_split_problem():
    assert split_problem(100, 60, 20, 20) is None
    assert split_problem(100, None, None, None) is None
    assert split_problem(100, 80, 30, None) == "The planned split (110) is more than the line's 100 units."


def lines(**fields):
    return LineForm(**{k: list(v) for k, v in fields.items()})


def test_parse_lines_reads_lines_and_skips_blank_ones():
    parsed = parse_lines(
        lines(sku=["1", "", "2"], units=["100", "", "50"], price=["2.5", "", "1,000.25"],
              per_carton=["50", "", ""], uk=["60", "", ""], fr=["40", "", ""]),
        {1, 2},
    )
    assert [(p.sku_id, p.units, str(p.unit_price)) for p in parsed] == [(1, 100, "2.50"), (2, 50, "1000.25")]
    assert parsed[0].units_per_carton == 50 and parsed[0].split_amazon_uk == 60
    assert parsed[1].split_amazon_uk is None


@pytest.mark.parametrize(
    "form, message",
    [
        (dict(sku=[""], units=[""], price=[""]), "Add at least one line"),
        (dict(sku=["9"], units=["10"], price=["1"]), "Line 1: that SKU can't be ordered"),
        (dict(sku=["1"], units=[""], price=["1"]), "Line 1: enter the number of units"),
        (dict(sku=["1"], units=["0"], price=["1"]), "Line 1: units can't be less than 1"),
        (dict(sku=["1"], units=["1.5"], price=["1"]), "Line 1: units must be a whole number"),
        (dict(sku=["1"], units=["10"], price=[""]), "Line 1: enter the unit price"),
        (dict(sku=["1"], units=["10"], price=["-1"]), "Line 1: unit price can't be negative"),
        (dict(sku=["1"], units=["10"], price=["nan"]), "Line 1: unit price must be a number"),
        (dict(sku=["1"], units=["10"], price=["1"], length=["9999999"]), "Line 1: carton length is too large"),
        (dict(sku=["1", "1"], units=["10", "10"], price=["1", "1"], uk=["", "8"], fr=["", "5"]),
         "Line 2: The planned split (13) is more than the line's 10 units."),
    ],
)
def test_parse_lines_names_the_problem(form, message):
    with pytest.raises(OrderError) as error:
        parse_lines(lines(**form), {1})
    assert message in str(error.value)


def test_attachments_must_really_be_pdf_jpg_or_png():
    assert check_attachment("proforma.pdf", PDF) == "pdf"
    assert check_attachment("photo.PNG", PNG) == "png"
    assert check_attachment("photo.jpeg", b"\xff\xd8\xff\xe0" + b"\x00" * 10) == "jpg"
    for name, data, message in [
        ("virus.exe", b"MZ\x90\x00", "isn't a PDF, JPG or PNG"),
        ("fake.pdf", b"<html>", "isn't a PDF, JPG or PNG"),  # contents are checked, not the name
        ("pdf-named.txt", PDF, "isn't a PDF, JPG or PNG"),
        ("empty.pdf", b"", "is empty"),
        ("huge.pdf", PDF + b"0" * (10 * 1024 * 1024), "is over 10 MB"),
    ]:
        with pytest.raises(OrderError, match=message):
            check_attachment(name, data)


# ---------------------------------------------------------------- helpers for the web tests


def add_supplier(db, name="Ningbo Bags", **fields):
    # The default currency / production days columns are left over and unused: orders don't read them.
    supplier = Supplier(type="goods", name=name, default_currency="CNY", default_production_days=30, **fields)
    db.add(supplier)
    db.commit()
    return supplier


def order_form(supplier, sku_lines, **header):
    """Form data for the full order form (Move to production, Edit). sku_lines: [(sku, units, price), ...]."""
    data = {
        "supplier_id": str(supplier.id), "order_date": "2026-10-05", "currency": "USD", "incoterm": "FOB",
        "deposit_type": "percent", "deposit_value": "30",
        "lead_time_days": "30",
        "line_sku": [str(s.id) for s, _, _ in sku_lines],
        "line_units": [str(u) for _, u, _ in sku_lines],
        "line_price": [str(p) for _, _, p in sku_lines],
        "line_name": [s.title or "Test product" for s, _, _ in sku_lines],
        "line_colour": [s.colour or "Natural" for s, _, _ in sku_lines],
        "line_size": [s.size or "Standard" for s, _, _ in sku_lines],
        "line_material": [s.material or "Felt" for s, _, _ in sku_lines],
    }
    data.update(header)
    return data


def make_order(db, supplier, sku, units, status="in_production", shipped=0, year=2026, seq=None):
    seq = seq or next_po_number(db, year)[0]
    order = PurchaseOrder(po_number=format_po_number(year, seq), year=year, seq=seq, supplier_id=supplier.id,
                          order_date=date(year, 10, 1), currency="USD", status=status,
                          expected_ready_date=date(local_today().year, 11, 15))
    order.lines.append(PurchaseOrderLine(position=0, sku_id=sku.id, units=units, unit_price=2, shipped_units=shipped,
        product_name=sku.title or "Test product", colour=sku.colour or "Natural", size=sku.size or "Standard", material=sku.material or "Felt"))
    db.add(order)
    db.commit()
    return order


# ---------------------------------------------------------------- suppliers


def test_add_edit_and_deactivate_a_supplier(logged_in, db):
    page = logged_in.get("/suppliers")
    assert page.status_code == 200 and "No suppliers yet" in page.text

    response = logged_in.post("/suppliers/new", data={
        "type": "goods", "name": "Ningbo Bags", "company": "Ningbo Bags Co. Ltd", "city": "Ningbo",
        "country": "China", "contact_person": "Lily", "email": "lily@example.com", "phone": "WeChat lily88",
        "website": "https://ningbo.en.alibaba.com", "default_currency": "CNY", "default_production_days": "35",
    }, follow_redirects=False)
    assert response.status_code == 303
    supplier = db.scalar(select(Supplier))
    assert supplier.name == "Ningbo Bags" and supplier.contact_person == "Lily"
    # No default currency or production days any more: posted ones are ignored.
    assert supplier.default_currency is None and supplier.default_production_days is None
    html = logged_in.get("/suppliers/new").text
    assert 'name="default_currency"' not in html and 'name="default_production_days"' not in html

    logged_in.post("/suppliers/new", data={"type": "forwarder", "name": "Fast Freight"})

    html = logged_in.get("/suppliers", params={"type": "goods"}).text
    assert "Ningbo Bags" in html and "Fast Freight" not in html
    html = logged_in.get("/suppliers", params={"q": "lily"}).text
    assert "Ningbo Bags" in html and "Fast Freight" not in html

    logged_in.post(f"/suppliers/{supplier.id}/edit", data={"type": "goods", "name": "Ningbo Bags 2"})
    db.expire_all()
    assert db.get(Supplier, supplier.id).name == "Ningbo Bags 2"

    logged_in.post(f"/suppliers/{supplier.id}/active", data={"active": "false"})
    db.expire_all()
    assert not db.get(Supplier, supplier.id).active
    assert "Ningbo Bags 2" not in logged_in.get("/suppliers").text  # active only by default
    assert "Ningbo Bags 2" in logged_in.get("/suppliers", params={"show": "all"}).text


def test_supplier_form_checks_its_fields(logged_in, db):
    for data, message in [
        ({"type": "goods", "name": " "}, "Please enter a name."),
        ({"type": "nope", "name": "X"}, "Choose a type"),
        ({"type": "goods", "name": "X", "website": "javascript:alert(1)"}, "must start with https://"),
        ({"type": "goods", "name": "X" * 201}, "too long"),
    ]:
        response = logged_in.post("/suppliers/new", data=data)
        assert response.status_code == 400 and message in unescape(response.text)
    assert db.scalar(select(Supplier)) is None


def test_suppliers_used_on_orders_are_never_deleted(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    make_order(db, supplier, orange, 100)
    html = logged_in.get("/suppliers").text
    assert f"/suppliers/{supplier.id}/delete" in html and "Deactivate" in html  # super admin
    page = unescape(logged_in.post(f"/suppliers/{supplier.id}/delete").text)
    assert "is used by an order or shipment, so it can't be deleted. Deactivate it instead." in page
    db.expire_all()
    assert db.get(Supplier, supplier.id) is not None


def test_suppliers_are_only_added_from_the_suppliers_menu(logged_in, db):
    orange, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 10)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    assert 'id="add-supplier"' not in html and "Add a goods supplier" not in html
    assert logged_in.post("/suppliers/quick", data={"name": "Quick Co"}).status_code in (404, 405)


# ---------------------------------------------------------------- orders


def owner(db):
    return db.scalar(select(User).where(User.email == "owner@example.com"))


def new_order_form(assignee, sku_lines, **fields):
    """Form data for the short New order form. sku_lines: [(sku, units), ...]."""
    data = {
        "assignee_id": str(assignee.id) if assignee else "",
        "line_sku": [str(s.id) for s, _ in sku_lines],
        "line_units": [str(u) for _, u in sku_lines],
        "line_name": [s.title or "Test product" for s, _ in sku_lines],
        "line_colour": [s.colour or "Natural" for s, _ in sku_lines],
        "line_size": [s.size or "Standard" for s, _ in sku_lines],
        "line_material": [s.material or "Felt" for s, _ in sku_lines],
    }
    data.update(fields)
    return data


def start_order(client, db, sku_lines, assignee=None, **fields):
    """Create an order through the New order form; returns it (Finding supplier)."""
    response = client.post("/orders/new", data=new_order_form(assignee or owner(db), sku_lines, **fields),
                           follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    return db.get(PurchaseOrder, int(response.headers["location"].rsplit("/", 1)[1]))


def po(n):
    return format_po_number(local_today().year, n)


# ---------------------------------------------------------------- Stage 1: new order


def test_new_order_starts_finding_a_supplier(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    html = logged_in.get("/orders/new").text
    # The picker offers master products only, never Amazon channel SKUs (older orders still save theirs).
    assert 'data-value="%d"' % orange.id not in html and 'data-value="%d"' % red.id not in html
    assert "Olivia Owner (you)" in html and 'name="line_target"' in html and 'name="target_unit_price"' not in html
    assert 'placeholder="DD/MM/YYYY"' in html  # the target date is typed UK-style
    assert 'name="line_price"' not in html and 'name="supplier_id"' not in html  # prices come later

    order = start_order(logged_in, db, [(orange, 100), (orange_fr, 40)], line_target=["2.5", ""],
                        target_date="30/11/2026", notes="Thicker fabric")
    assert order.po_number == po(1) and order.status == "finding_supplier"
    assert order.supplier_id is None and order.currency is None and order.order_date is None
    assert [(line.sku_id, line.units, line.unit_price) for line in order.lines] == [(orange.id, 100, None), (orange_fr.id, 40, None)]
    assert order.assignee.email == "owner@example.com"
    assert [line.target_unit_price for line in order.lines] == [Decimal("2.5"), None]  # per line, USD
    assert order.target_date == date(2026, 11, 30) and order.notes == "Thicker fabric"
    assert [(h.from_status, h.to_status, h.user_name) for h in order.history] == [(None, "finding_supplier", "Olivia Owner")]
    assert "isn't set up" in order.asana_error  # Asana not configured: still saved

    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    for text in [po(1), "Finding supplier", "Move to production", "assigned to", "Olivia Owner", "Retry Asana",
                 "No Asana task", "Target unit price", "Cancel order"]:
        assert text in page, text
    assert 'href="#agreement"' not in page and "Mark ready for shipment" not in page and "Payments" not in page

    assert start_order(logged_in, db, [(orange, 5)]).po_number == po(2)


def test_new_order_form_checks(logged_in, db):
    orange, *_ = seed(db)
    for data, message in [
        (new_order_form(None, [(orange, 10)]), "Choose who will find the supplier."),
        (new_order_form(owner(db), []), "Add at least one line"),
        (new_order_form(owner(db), [(orange, 0)]), "Line 1: units can't be less than 1."),
        (new_order_form(owner(db), [(orange, 10)], target_date="soon"), "The target date must be a date like 25/12/2026 (DD/MM/YYYY)."),
    ]:
        response = logged_in.post("/orders/new", data=data)
        assert response.status_code == 400 and message in unescape(response.text), message
    assert db.scalar(select(PurchaseOrder)) is None


def test_admins_can_change_the_assignee_and_lines(logged_in, as_manager, db):
    orange, orange_fr, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 100)])
    manager = db.scalar(select(User).where(User.email == "manager@example.com"))
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'action="/orders/%d/edit-new"' % order.id in html and "Mia Manager" in html
    response = logged_in.post(f"/orders/{order.id}/edit-new", data=new_order_form(manager, [(orange, 120), (orange_fr, 10)]),
                              follow_redirects=False)
    assert response.status_code == 303
    order = fresh(db, order)
    assert order.assignee_id == manager.id and [(x.sku_id, x.units) for x in order.lines] == [(orange.id, 120), (orange_fr.id, 10)]
    assert order.status == "finding_supplier" and len(order.history) == 1  # editing doesn't change the stage
    # Inventory managers can too, on any order.
    assert as_manager.get(f"/orders/{order.id}/edit").status_code == 200
    as_manager.post(f"/orders/{order.id}/edit-new", data=new_order_form(manager, [(orange, 90)]))
    assert [x.units for x in fresh(db, order).lines] == [90]


# ---------------------------------------------------------------- Stage 2: move to production


def fresh(db, order):
    db.expire_all()
    return db.get(PurchaseOrder, order.id)


def test_move_to_production(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100), (orange_fr, 40)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    assert "Move to production: " + po(1) in html and "Submit order" in html and 'name="status"' not in html
    assert 'name="line_units" value="100"' in html and 'name="line_units" value="40"' in html  # pre-filled
    assert f'name="order_date" id="order_date" value="{local_today():%d/%m/%Y}"' in html  # DD/MM/YYYY

    data = order_form(supplier, [(orange, 100, "2.50"), (orange_fr, 40, "3")],
                      line_uk=["60", ""], line_fr=["40", ""], line_private=["", ""],
                      packaging_notes="FNSKU labels on every bag")
    response = logged_in.post(f"/orders/{order.id}/submit", data=data,
                              files=[("attachments", ("proforma.pdf", PDF, "application/pdf"))], follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order)
    assert order.status == "in_production" and order.supplier_id == supplier.id and order.currency == "USD"
    assert order.total_units == 140 and order.total_value == Decimal("370")
    assert order.deposit_amount == Decimal("111") and order.balance_amount == Decimal("259")
    assert order.expected_ready_date == date(2026, 11, 4)  # calculated from the order date plus the required 30-day lead time
    assert order.currency == "USD"  # USD unless changed, whatever the supplier used to default to
    assert [h.to_status for h in order.history] == ["finding_supplier", "in_production"]
    assert [a.filename for a in order.attachments] == ["proforma.pdf"]

    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    for text in ["In production", "Ningbo Bags", "$370.00", "$111.00", "Not paid", "FNSKU labels on every bag",
                 "proforma.pdf", "Finding supplier → ", "Unit price", "Line total",
                 "Amazon UK 60 · Amazon FR 40 · Private UK 0", "Mark ready for shipment", "Supplier Agreement", "Cancel order"]:
        assert text in page, text
    assert "Move to production" not in page
    # It can't be submitted twice.
    assert logged_in.get(f"/orders/{order.id}/submit").status_code == 403


def test_submit_needs_supplier_currency_and_prices(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    inactive = add_supplier(db, name="Old Supplier", active=False)
    order = start_order(logged_in, db, [(orange, 10)])
    for data, message in [
        (order_form(supplier, [(orange, 10, "")]), "Line 1: enter the unit price."),
        (order_form(supplier, [(orange, 10, "1")], currency=""), "Choose a currency."),
        (order_form(supplier, [(orange, 10, "1")], order_date=""), "Please enter the order date (DD/MM/YYYY)."),
        (order_form(supplier, [(orange, 10, "1")], supplier_id=""), "Supplier is required before moving this order to Production."),
        (order_form(inactive, [(orange, 10, "1")]), "deactivated"),
        (order_form(supplier, [(orange, 10, "1")], line_uk=["11"]), "Line 1: The planned split (11) is more than the line's 10 units."),
    ]:
        response = logged_in.post(f"/orders/{order.id}/submit", data=data)
        assert response.status_code == 400 and message in unescape(response.text), message
    assert 'name="line_uk" value="11"' in unescape(response.text)  # what was typed is kept
    order = fresh(db, order)
    assert order.status == "finding_supplier" and order.supplier_id is None


def test_edit_an_order_in_production_keeps_its_number_and_status(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert "Edit PO-2026-001" in html and 'name="line_units" value="100"' in html and "Save order" in html
    data = order_form(supplier, [(orange_fr, 25, "4")], order_date="2027-01-10")
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    order = fresh(db, order)
    assert order.po_number == "PO-2026-001" and order.status == "in_production"
    assert [(line.sku_id, line.units) for line in order.lines] == [(orange_fr.id, 25)]


# ---------------------------------------------------------------- Stages 3 and 4, cancel, delete


def test_ready_complete_and_cancel_are_logged(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)
    page = logged_in.get(f"/orders/{order.id}").text
    assert "confirm('Mark PO-2026-001 ready for shipment?" in page and "confirm('Cancel PO-2026-001?" in page

    logged_in.post(f"/orders/{order.id}/complete")  # not yet: it isn't ready for shipment
    assert fresh(db, order).status == "in_production"
    logged_in.post(f"/orders/{order.id}/ready")
    assert fresh(db, order).status == "ready_for_shipment"
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Create shipment" in page and "Mark as completed" in page and "Cancel order" not in page
    logged_in.post(f"/orders/{order.id}/cancel")  # too late to cancel
    assert fresh(db, order).status == "ready_for_shipment"
    # Nothing has been shipped, so it can't simply be completed...
    page = unescape(logged_in.post(f"/orders/{order.id}/complete").text)
    assert "PO-2026-001 can't be completed yet: BPB-2P-O: 100 units not on any shipment." in page
    assert fresh(db, order).status == "ready_for_shipment"
    # ...but a genuine short delivery can be completed with a reason.
    logged_in.post(f"/orders/{order.id}/complete-shortfall", data={"reason": "Supplier cancelled the whole run"})
    order = fresh(db, order)
    assert order.status == "completed"
    assert [(h.from_status, h.to_status, h.user_name) for h in order.history] == [
        ("in_production", "ready_for_shipment", "Olivia Owner"), ("ready_for_shipment", "completed", "Olivia Owner")]

    finding = start_order(logged_in, db, [(orange, 5)])
    logged_in.post(f"/orders/{finding.id}/cancel")
    assert fresh(db, finding).status == "cancelled"


def test_super_admins_delete_orders_after_typing_the_po_number(logged_in, as_admin, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)  # in production: any status can be deleted
    assert 'data-expected="PO-2026-001"' in logged_in.get(f"/orders/{order.id}").text  # type it to confirm
    logged_in.post(f"/orders/{order.id}/delete", data={"confirm": "PO-2026-999"})  # wrong number
    assert fresh(db, order) is not None
    assert as_admin.post(f"/orders/{order.id}/delete", data={"confirm": "PO-2026-001"}).status_code == 403
    assert "delete-dialog" not in as_admin.get(f"/orders/{order.id}").text
    order_id = order.id
    logged_in.post(f"/orders/{order_id}/delete", data={"confirm": "po-2026-001"})
    db.expire_all()
    assert db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == order_id)) is None


def test_attachments_upload_download_and_remove(logged_in, as_manager, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)
    logged_in.post(f"/orders/{order.id}/attachments", files=[("attachments", ("label.png", PNG, "image/png"))])
    attachment = db.scalar(select(PurchaseOrderAttachment))
    assert attachment.filename == "label.png" and attachment.content_type == "image/png"
    assert attachment.stored_name != "label.png"  # stored under a random name

    for client in (logged_in, as_manager):  # everyone can view the files
        response = client.get(f"/orders/{order.id}/attachments/{attachment.id}")
        assert response.status_code == 200 and response.content == PNG
        assert response.headers["content-type"] == "image/png"
    assert logged_in.get(f"/orders/{order.id + 1}/attachments/{attachment.id}").status_code == 404

    response = logged_in.post(f"/orders/{order.id}/attachments", files=[("attachments", ("x.exe", b"MZ", "application/octet-stream"))])
    assert "x.exe isn't a PDF, JPG or PNG." in unescape(response.text)

    assert as_manager.post(f"/orders/{order.id}/attachments/{attachment.id}/delete").status_code == 403
    logged_in.post(f"/orders/{order.id}/attachments/{attachment.id}/delete")
    db.expire_all()
    assert db.scalar(select(PurchaseOrderAttachment)) is None


def test_orders_list_search_and_filters(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    ningbo = add_supplier(db)
    other = add_supplier(db, name="Shenzhen Pots")
    make_order(db, ningbo, orange, 100, status="in_production")
    make_order(db, other, orange_fr, 40, status="ready_for_shipment")

    html = logged_in.get("/orders").text
    assert html.index("PO-2026-001") < html.index("PO-2026-002")  # by status: In production before Ready for shipment
    assert "$200.00" in html and f"Ready ≈ 15/11/{local_today().year}" in html and "In production" in html
    options = html.split('name="status"')[1].split("</select>")[0]
    assert [label for label in ["Finding supplier", "In production", "Ready for shipment", "Shipped", "Completed", "Cancelled", "Draft"]
            if f">{label}</option>" in options] == ["Finding supplier", "In production", "Ready for shipment", "Completed", "Cancelled"]

    def found(**params):
        html = logged_in.get("/orders", params=params).text
        return [n for n in ("PO-2026-001", "PO-2026-002") if n in html]

    assert found(q="002") == ["PO-2026-002"]
    assert found(q="BPB-2P-O - Fr") == ["PO-2026-002"]
    assert found(q="bpb-2p-o") == ["PO-2026-001", "PO-2026-002"]
    assert found(status="in_production") == ["PO-2026-001"]
    assert found(supplier=str(other.id)) == ["PO-2026-002"]
    assert found(sku_id=orange.id, open="true") == ["PO-2026-001"]


# ---------------------------------------------------------------- stock integration


def test_production_counts_in_production_and_ready_orders_minus_shipments(db):
    orange, orange_fr, red, *_ = seed(db)
    supplier = add_supplier(db)
    make_order(db, supplier, orange, 100, status="in_production")
    make_order(db, supplier, orange, 50, status="ready_for_shipment", shipped=20)
    for status in ("finding_supplier", "completed", "cancelled"):
        make_order(db, supplier, orange, 1000, status=status)
    make_order(db, supplier, red, 7, status="in_production")
    assert production_units(db, [orange.id, orange_fr.id, red.id]) == {orange.id: 130, orange_fr.id: 0, red.id: 7}
    assert production_units(db, []) == {}


def test_production_shows_on_stock_cards_and_counts_in_the_pipeline(logged_in, db):
    orange, *_ = seed(db)
    tick(db, orange)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="in_production")
    planned = start_order(logged_in, db, [(orange, 500)])  # finding a supplier: not counted

    html = logged_in.get("/stock?view=unmapped").text
    box = html.split(f'href="/orders?sku_id={orange.id}&amp;open=1"')[1].split("</a>")[0]
    assert ">100</div>" in box

    page = logged_in.get(f"/skus/{orange.id}").text
    assert "Based on 1,334 units" in page  # 1,234 at Amazon + 100 in production (not the 500 planned)
    open_orders = page.split('id="open-orders"')[1].split("</section>")[0]
    assert f'href="/orders/{order.id}"' in open_orders and "100 units" in open_orders
    assert "In production" in open_orders and f"Ready ≈ 15/11/{local_today().year}" in open_orders
    assert f'href="/orders/{planned.id}"' in open_orders and "Planned (finding supplier)" in open_orders

    linked = logged_in.get("/orders", params={"sku_id": orange.id, "open": "true"}).text
    assert "PO-2026-001" in linked and "In production or ready for shipment</span>" in linked


# ---------------------------------------------------------------- permissions


def test_inventory_managers_run_any_order_but_not_its_money_or_deletes(as_manager, logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    in_production = make_order(db, supplier, orange, 100)
    others = start_order(as_manager, db, [(orange, 20)])  # assigned to Olivia

    html = as_manager.get("/orders").text
    assert "PO-2026-001" in html and 'href="/orders/new"' in html  # anyone can start an order
    page = as_manager.get(f"/orders/{in_production.id}").text
    assert "Mark ready for shipment" in page and f"/orders/{in_production.id}/edit" in page and " Upload</button>" in page
    assert "Cancel order" not in page and "status-dialog" not in page and "delete-dialog" not in page
    assert "Move to production" in as_manager.get(f"/orders/{others.id}").text  # any order, not only theirs

    for method, path, data in [
        ("post", f"/orders/{others.id}/cancel", None),
        ("post", f"/orders/{in_production.id}/cancel", None),
        ("post", f"/orders/{in_production.id}/status", {"status": "ready_for_shipment"}),
        ("post", f"/orders/{others.id}/delete", {"confirm": "PO-2026-002"}),
        ("post", f"/suppliers/{supplier.id}/active", {"active": "false"}),
        ("post", f"/suppliers/{supplier.id}/delete", None),
    ]:
        response = getattr(as_manager, method)(path, data=data) if data else getattr(as_manager, method)(path)
        assert response.status_code == 403, (method, path)

    # Someone else's order: they fill it in and submit it (prices too, as it isn't submitted yet).
    response = as_manager.post(f"/orders/{others.id}/submit", data=order_form(supplier, [(orange, 20, "1.5")]),
                               follow_redirects=False)
    assert response.status_code == 303
    assert fresh(db, others).status == "in_production" and fresh(db, others).history[-1].user_name == "Mia Manager"

    # Once submitted, the agreed money is read-only: posted prices and payments are ignored.
    html = as_manager.get(f"/orders/{in_production.id}/edit").text
    assert re.search(r'<input type="hidden" name="supplier_id"[^>]*disabled', html) and 'id="supplier-button"' in html
    data = order_form(supplier, [(orange, 120, "9")], currency="EUR", deposit_paid_date="2026-10-06")
    assert as_manager.post(f"/orders/{in_production.id}/edit", data=data, follow_redirects=False).status_code == 303
    order = fresh(db, in_production)
    assert [(line.units, line.unit_price) for line in order.lines] == [(120, 2)]
    assert order.currency == "USD" and order.deposit_paid_date is None
    response = as_manager.post(f"/orders/{in_production.id}/edit",
                               data=order_form(supplier, [(orange, 120, "2"), (orange_fr, 5, "2")]))
    assert "Only admins can add or remove SKUs once an order is submitted" in unescape(response.text)

    # And on through the stages.
    as_manager.post(f"/orders/{in_production.id}/ready")
    assert fresh(db, in_production).status == "ready_for_shipment"
    as_manager.post(f"/orders/{in_production.id}/complete")  # nothing shipped: refused
    assert fresh(db, in_production).status == "ready_for_shipment"
    assert as_manager.post(f"/orders/{in_production.id}/complete-shortfall", data={"reason": "Supplier short-shipped"}).status_code == 403
    assert db.get(Supplier, supplier.id).active


def test_admins_run_orders_and_change_money_but_not_delete_or_go_backwards(as_admin, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    admin = db.scalar(select(User).where(User.email == "admin@example.com"))
    order = start_order(as_admin, db, [(orange, 5)], assignee=admin)
    assert as_admin.get("/suppliers").status_code == 200
    as_admin.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 5, "1")]))
    # Prices can still change after submission.
    as_admin.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 5, "1.25")], currency="GBP"))
    assert fresh(db, order).lines[0].unit_price == Decimal("1.25") and fresh(db, order).currency == "GBP"
    as_admin.post(f"/orders/{order.id}/ready")
    assert as_admin.post(f"/orders/{order.id}/status", data={"status": "in_production"}).status_code == 403
    assert fresh(db, order).status == "ready_for_shipment"
    as_admin.post(f"/orders/{order.id}/complete-shortfall", data={"reason": "Supplier short-shipped 5 units"})
    assert fresh(db, order).status == "completed"
    assert as_admin.post(f"/orders/{order.id}/delete", data={"confirm": order.po_number}).status_code == 403


def test_plain_number():
    assert plain_number(Decimal("30.00")) == "30"
    assert plain_number(Decimal("2.5000")) == "2.5"
    assert plain_number(Decimal("100.0")) == "100"
    assert plain_number(Decimal("0.0125")) == "0.0125"
    assert plain_number(None) == "" and plain_number(7) == "7"
