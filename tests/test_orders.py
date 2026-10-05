"""Suppliers, purchase orders and their place on the Stock tab (PLAN.md sections 6 and 9)."""
from datetime import date
from decimal import Decimal
from html import unescape

import pytest
from sqlalchemy import select

from app.models import PurchaseOrder, PurchaseOrderAttachment, PurchaseOrderLine, Supplier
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
    assert [(p.sku_id, p.units, str(p.unit_price)) for p in parsed] == [(1, 100, "2.5"), (2, 50, "1000.25")]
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
    supplier = Supplier(type="goods", name=name, default_currency="USD", default_production_days=30, **fields)
    db.add(supplier)
    db.commit()
    return supplier


def order_form(supplier, sku_lines, **header):
    """Form data for the order form. sku_lines: [(sku, units, price), ...]."""
    data = {
        "supplier_id": str(supplier.id), "order_date": "2026-10-05", "currency": "USD", "status": "draft",
        "deposit_type": "percent", "deposit_value": "30",
        "line_sku": [str(s.id) for s, _, _ in sku_lines],
        "line_units": [str(u) for _, u, _ in sku_lines],
        "line_price": [str(p) for _, _, p in sku_lines],
    }
    data.update(header)
    return data


def make_order(db, supplier, sku, units, status="confirmed", shipped=0, year=2026, seq=None):
    seq = seq or next_po_number(db, year)[0]
    order = PurchaseOrder(po_number=format_po_number(year, seq), year=year, seq=seq, supplier_id=supplier.id,
                          order_date=date(year, 10, 1), currency="USD", status=status,
                          expected_ready_date=date(local_today().year, 11, 15))
    order.lines.append(PurchaseOrderLine(position=0, sku_id=sku.id, units=units, unit_price=2, shipped_units=shipped))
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
    assert supplier.name == "Ningbo Bags" and supplier.default_currency == "CNY" and supplier.default_production_days == 35

    logged_in.post("/suppliers/new", data={"type": "forwarder", "name": "Fast Freight", "default_currency": "USD"})
    forwarder = db.scalar(select(Supplier).where(Supplier.type == "forwarder"))
    assert forwarder.default_currency is None  # goods suppliers only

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
        ({"type": "goods", "name": "X", "default_production_days": "soon"}, "whole number of days"),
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
    assert "/delete" not in html and "Deactivate" in html
    logged_in.post(f"/suppliers/{supplier.id}/active", data={"active": "false"})
    db.expire_all()
    assert db.get(Supplier, supplier.id) is not None


def test_quick_add_supplier_from_the_order_form(logged_in, db):
    response = logged_in.post("/suppliers/quick", data={"name": "Quick Co", "default_currency": "GBP",
                                                        "default_production_days": "20"})
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Quick Co" and body["currency"] == "GBP" and body["production_days"] == 20
    assert db.get(Supplier, body["id"]).type == "goods"
    assert logged_in.post("/suppliers/quick", data={"name": ""}).json() == {"error": "Please enter a name."}


# ---------------------------------------------------------------- orders


def test_create_an_order(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    supplier = add_supplier(db)
    inactive = add_supplier(db, name="Old Supplier", active=False)
    add_supplier(db, name="Some Forwarder").type = "forwarder"
    db.commit()

    html = logged_in.get("/orders/new").text
    assert "Ningbo Bags" in html and "Old Supplier" not in html and "Some Forwarder" not in html
    assert "(given when saved)" in html
    assert 'data-value="%d"' % orange.id in html and 'data-value="%d"' % red.id not in html  # active SKUs only
    assert "Add a goods supplier" in html  # the quick "Add supplier" window

    data = order_form(supplier, [(orange, 100, "2.50"), (orange_fr, 40, "3")],
                      line_uk=["60", ""], line_fr=["40", ""], line_private=["", ""],
                      notes="Rush please", packaging_notes="FNSKU labels on every bag")
    response = logged_in.post("/orders/new", data=data, files=[("attachments", ("proforma.pdf", PDF, "application/pdf"))],
                              follow_redirects=False)
    assert response.status_code == 303, response.text
    order = db.scalar(select(PurchaseOrder))
    assert response.headers["location"] == f"/orders/{order.id}"
    assert order.po_number == "PO-2026-001" and order.status == "draft" and order.currency == "USD"
    assert order.total_units == 140 and order.total_value == Decimal("370")
    assert order.deposit_amount == Decimal("111") and order.balance_amount == Decimal("259")
    assert order.expected_ready_date == date(2026, 11, 4)  # order date + the supplier's 30 days
    assert [h.to_status for h in order.history] == ["draft"] and order.history[0].user_name == "Olivia Owner"
    assert [a.filename for a in order.attachments] == ["proforma.pdf"]

    page = logged_in.get(f"/orders/{order.id}").text
    for text in ["PO-2026-001", "Ningbo Bags", "BPB-2P-O", "$370.00", "$111.00", "Not paid", "Rush please",
                 "FNSKU labels on every bag", "proforma.pdf", "Created as", "Shipped", "Remaining",
                 "Amazon UK 60 · Amazon FR 40 · Private UK 0", "Delete draft"]:
        assert text in unescape(page), text

    # The second order that year gets the next number; deactivated suppliers can't be chosen.
    logged_in.post("/orders/new", data=order_form(supplier, [(orange, 10, "1")]))
    assert db.scalar(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).po_number == "PO-2026-002"
    response = logged_in.post("/orders/new", data=order_form(inactive, [(orange, 10, "1")]))
    assert response.status_code == 400 and "deactivated" in unescape(response.text)


def test_order_form_errors_keep_what_was_typed_and_save_nothing(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    response = logged_in.post("/orders/new", data=order_form(supplier, [(orange, 10, "1")], line_uk=["11"]))
    assert response.status_code == 400
    html = unescape(response.text)
    assert "Line 1: The planned split (11) is more than the line's 10 units." in html
    assert 'name="line_uk" value="11"' in html  # nothing lost
    response = logged_in.post("/orders/new", data=order_form(supplier, [(orange, 10, "1")]),
                              files=[("attachments", ("evil.pdf", b"<script>", "application/pdf"))])
    assert response.status_code == 400 and "evil.pdf isn't a PDF, JPG or PNG." in unescape(response.text)
    assert db.scalar(select(PurchaseOrder)) is None


def test_edit_an_order_keeps_its_number(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="draft")
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert "PO-2026-001" in html and 'name="line_units" value="100"' in html

    data = order_form(supplier, [(orange_fr, 25, "4")], order_date="2027-01-10", status="confirmed")
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert order.po_number == "PO-2026-001"  # the number never changes
    assert [(line.sku_id, line.units) for line in order.lines] == [(orange_fr.id, 25)]
    assert order.status == "confirmed" and [h.to_status for h in order.history][-1] == "confirmed"


def test_status_changes_are_logged_and_only_drafts_can_be_deleted(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="draft")
    logged_in.post(f"/orders/{order.id}/status", data={"status": "in_production"})
    logged_in.post(f"/orders/{order.id}/status", data={"status": "cancelled"})
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert order.status == "cancelled"
    assert [(h.from_status, h.to_status) for h in order.history] == [("draft", "in_production"), ("in_production", "cancelled")]
    assert all(h.user_name == "Olivia Owner" for h in order.history)

    page = logged_in.get(f"/orders/{order.id}").text
    assert "Delete draft" not in page and "confirm('Cancel this order?" in page
    logged_in.post(f"/orders/{order.id}/delete")
    db.expire_all()
    assert db.get(PurchaseOrder, order.id) is not None  # not a draft: kept

    draft = make_order(db, supplier, orange, 5, status="draft")
    logged_in.post(f"/orders/{draft.id}/delete")
    db.expire_all()
    # (a fresh query: db.get() on an object deleted elsewhere raises instead of returning None)
    assert db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == draft.id)) is None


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
    # The message shows on the page the upload redirects to (once: it's a one-off flash).
    assert "x.exe isn't a PDF, JPG or PNG." in unescape(response.text)

    assert as_manager.post(f"/orders/{order.id}/attachments/{attachment.id}/delete").status_code == 403
    logged_in.post(f"/orders/{order.id}/attachments/{attachment.id}/delete")
    db.expire_all()
    assert db.scalar(select(PurchaseOrderAttachment)) is None


def test_orders_list_search_and_filters(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    ningbo = add_supplier(db)
    other = add_supplier(db, name="Shenzhen Pots")
    first = make_order(db, ningbo, orange, 100, status="confirmed")
    second = make_order(db, other, orange_fr, 40, status="draft")
    second.order_date = date(2026, 10, 3)
    db.commit()

    html = logged_in.get("/orders").text
    assert html.index("PO-2026-002") < html.index("PO-2026-001")  # newest first
    assert "$200.00" in html and "Ready 15 Nov" in html and "Confirmed" in html

    def found(**params):
        html = logged_in.get("/orders", params=params).text
        return [po for po in ("PO-2026-001", "PO-2026-002") if po in html]

    assert found(q="002") == ["PO-2026-002"]
    assert found(q="BPB-2P-O - Fr") == ["PO-2026-002"]
    assert found(q="bpb-2p-o") == ["PO-2026-001", "PO-2026-002"]
    assert found(status="confirmed") == ["PO-2026-001"]
    assert found(supplier=str(other.id)) == ["PO-2026-002"]
    assert found(sku_id=orange.id, open="true") == ["PO-2026-001"]
    assert first.id != second.id


# ---------------------------------------------------------------- stock integration


def test_production_units_count_confirmed_in_production_and_ready_minus_shipped(db):
    orange, orange_fr, red, *_ = seed(db)
    supplier = add_supplier(db)
    make_order(db, supplier, orange, 100, status="confirmed")
    make_order(db, supplier, orange, 50, status="in_production", shipped=20)
    make_order(db, supplier, orange, 10, status="ready")
    for status in ("draft", "partly_shipped", "shipped", "closed", "cancelled"):
        make_order(db, supplier, orange, 1000, status=status)
    make_order(db, supplier, red, 7, status="ready")
    assert production_units(db, [orange.id, orange_fr.id, red.id]) == {orange.id: 140, orange_fr.id: 0, red.id: 7}
    assert production_units(db, []) == {}


def test_production_shows_on_stock_cards_and_counts_in_the_pipeline(logged_in, db):
    orange, *_ = seed(db)
    tick(db, orange)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="in_production")

    html = logged_in.get("/stock").text
    box = html.split(f'href="/orders?sku_id={orange.id}&amp;open=1"')[1].split("</a>")[0]
    assert ">100</div>" in box

    page = logged_in.get(f"/skus/{orange.id}").text
    assert "Based on 1,334 units" in page  # 1,234 at Amazon + 100 in production
    open_orders = page.split('id="open-orders"')[1].split("</section>")[0]
    assert f'href="/orders/{order.id}"' in open_orders and "100 units" in open_orders
    assert "In production" in open_orders and "Ready 15 Nov" in open_orders

    linked = logged_in.get("/orders", params={"sku_id": orange.id, "open": "true"}).text
    assert "PO-2026-001" in linked and "Confirmed, in production or ready" in linked


# ---------------------------------------------------------------- permissions


def test_inventory_managers_can_view_orders_but_not_change_them(as_manager, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100, status="draft")

    html = as_manager.get("/orders").text
    assert "PO-2026-001" in html and "New order" not in html and 'href="/orders/new"' not in html
    page = as_manager.get(f"/orders/{order.id}").text
    assert as_manager.get(f"/orders/{order.id}").status_code == 200
    assert "Edit" not in page.split("<main")[1].split("Lines")[0]
    assert "Change status" not in page and "Delete draft" not in page and "Attach</button>" not in page

    for method, path, data in [
        ("get", "/orders/new", None),
        ("post", "/orders/new", order_form(supplier, [(orange, 1, "1")])),
        ("get", f"/orders/{order.id}/edit", None),
        ("post", f"/orders/{order.id}/edit", order_form(supplier, [(orange, 1, "1")])),
        ("post", f"/orders/{order.id}/status", {"status": "confirmed"}),
        ("post", f"/orders/{order.id}/delete", None),
        ("post", f"/orders/{order.id}/attachments", None),
        ("get", "/suppliers", None),
        ("get", "/suppliers/new", None),
        ("post", "/suppliers/new", {"type": "goods", "name": "Sneaky"}),
        ("post", "/suppliers/quick", {"name": "Sneaky"}),
        ("post", f"/suppliers/{supplier.id}/active", {"active": "false"}),
    ]:
        response = getattr(as_manager, method)(path, data=data) if data else getattr(as_manager, method)(path)
        assert response.status_code == 403, (method, path)

    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert order.status == "draft" and order.total_units == 100
    assert db.scalar(select(Supplier).where(Supplier.name == "Sneaky")) is None
    assert db.get(Supplier, supplier.id).active


def test_admins_can_create_orders_and_suppliers(as_admin, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    assert as_admin.get("/suppliers").status_code == 200
    assert as_admin.get("/orders/new").status_code == 200
    response = as_admin.post("/orders/new", data=order_form(supplier, [(orange, 5, "1")]), follow_redirects=False)
    assert response.status_code == 303
    assert 'href="/orders/new"' in as_admin.get("/orders").text


def test_dates_default_to_today(logged_in, db):
    html = logged_in.get("/orders/new").text
    assert f'name="order_date" value="{local_today().isoformat()}"' in html


def test_plain_number():
    assert plain_number(Decimal("30.00")) == "30"
    assert plain_number(Decimal("2.5000")) == "2.5"
    assert plain_number(Decimal("100.0")) == "100"
    assert plain_number(Decimal("0.0125")) == "0.0125"
    assert plain_number(None) == "" and plain_number(7) == "7"
