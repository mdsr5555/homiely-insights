"""Orders' Payments: one currency for the whole order. VAT and miscellaneous charges are fields like
the fees (0 unless filled in): a % of the goods or an amount in the order's currency; every "%"
choice offers % or the order's currency only; the labelling fee and sample cost are amounts. They
go in the order total, deposit and balance, the order page, the Supplier Agreement (only when
present) and the activity log, with the same locks as the other prices."""
from decimal import Decimal as D
from html import unescape

from app.models import CompanyProfile, PurchaseOrder
from app.services import agreement

from .test_orders import add_supplier, make_order, order_form, start_order
from .test_supplier_agreement import bread_baskets
from .test_web import seed


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def options(html, name):
    select = html.split(f'name="{name}"')[1].split("</select>")[0]
    return [o.split(">", 1)[1].split("<")[0] for o in select.split("<option")[1:]]


def test_payment_fields_have_no_checkboxes_default_to_0_and_offer_only_percent_or_the_order_currency(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    payments = html.split(">Payments</h2>")[1].split("</fieldset>")[0]
    assert 'type="checkbox"' not in payments and "_enabled" not in payments
    assert 'name="vat_value" value="0"' in payments and 'name="misc_value" value="0.00"' in payments
    assert 'name="misc_description"' in payments
    for name in ("platform_fee_type", "vat_type", "misc_type", "deposit_type"):
        assert sorted(options(payments, name)) == ["%", "USD"], name  # never another currency
    assert 'name="labelling_fee_type"' not in payments and 'name="labelling_fee"' in payments  # an amount
    # A GBP order: GBP (and %) only.
    order.currency = "GBP"
    db.commit()
    html = logged_in.get(f"/orders/{order.id}/submit").text
    assert sorted(options(html, "vat_type")) == ["%", "GBP"] and "£" in html.split('name="labelling_fee"')[0][-400:]
    # Saving with nothing filled in: no VAT, no charges.
    response = logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 100, "2.50")]), follow_redirects=False)
    assert response.status_code == 303
    order = fresh(db, order.id)
    assert not order.vat_enabled and not order.misc_enabled and order.total_value == D("250")


def test_percent_vat_and_misc_amount_go_into_the_total_deposit_and_balance(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    submit = f"/orders/{order.id}/submit"
    for fields, message in [
        ({"vat_type": "percent", "vat_value": "120"}, "VAT: at most 100% of the goods."),
        ({"misc_type": "amount", "misc_value": "-5"}, "can't be negative"),
        ({"misc_type": "GBP", "misc_value": "5"}, "Miscellaneous charges: choose % or the order's currency."),
    ]:
        response = logged_in.post(submit, data=order_form(supplier, [(orange, 100, "2.50")], **fields))
        assert response.status_code == 400 and message in unescape(response.text), message
    response = logged_in.post(submit, data=order_form(
        supplier, [(orange, 100, "2.50")], vat_type="percent", vat_value="20", misc_type="amount", misc_value="30",
        misc_description="Custom inserts", labelling_fee="10"), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    # Goods 250 + labelling 10 + VAT 20% of the goods 50 + misc 30 = 340; 30% deposit 102, balance 238.
    assert (order.labelling_fee_amount, order.vat_amount, order.misc_amount, order.total_value) == (D("10"), D("50.00"), D("30"), D("340.00"))
    assert (order.deposit_amount, order.balance_amount) == (D("102.00"), D("238.00"))
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    vat = page.split('data-order-charge="vat"')[1].split("</div>")[0]
    misc = page.split('data-order-charge="misc"')[1].split("</div>")[0]
    assert "20% of the goods" in vat and "$50.00" in vat
    assert "Miscellaneous charges: Custom inserts" in misc and "USD 30.00" in misc and "$30.00" in misc
    assert "$340.00" in page and "$102.00" in page and "$238.00" in page
    assert "→ 20% of the goods" in page and "→ USD 30.00" in page  # the activity log
    # The edit form shows them again; the deposit is checked against the full total.
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'name="vat_value" value="20"' in html and 'name="misc_value" value="30.00"' in html
    response = logged_in.post(f"/orders/{order.id}/edit", data=order_form(
        supplier, [(orange, 100, "2.50")], vat_type="percent", vat_value="20", deposit_type="amount", deposit_value="301"))
    assert response.status_code == 400 and "The deposit can't be more than the order total." in unescape(response.text)


def test_an_older_percent_labelling_fee_shows_as_its_amount(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)  # 100 × $2
    order.labelling_fee, order.labelling_fee_type = D("5"), "percent"
    db.commit()
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'name="labelling_fee" value="10.00"' in html  # 5% of $200, as an amount


def test_the_agreement_has_their_own_lines_only_when_present(logged_in, db):
    order = bread_baskets(db)
    company = db.get(CompanyProfile, 1)
    terms = agreement.default_terms()

    def prices(o):
        doc = agreement.build(o, company, terms)
        [block] = [b for s in doc.sections if s.title == "Pricing and payment" for b in s.blocks if b.title == "Prices"]
        return [row[1] for row in block.table.rows], block.table.total[-1]

    items, total = prices(order)
    assert not any("VAT" in i or "Miscellaneous" in i for i in items)
    order.vat_enabled, order.vat_type, order.vat_value = True, "percent", D("20")
    order.misc_enabled, order.misc_type, order.misc_value, order.misc_description = True, "amount", D("40"), "Moulds"
    db.commit()
    items, total = prices(fresh(db, order.id))
    assert "VAT (20% of the goods)" in items and "Miscellaneous charges: Moulds (USD 40.00)" in items
    order = fresh(db, order.id)
    assert total == agreement.money("USD", order.total_value) and order.total_value == order.goods_total + order.fees_total + order.vat_amount + D("40")


def test_charges_are_locked_like_the_other_prices(logged_in, as_manager, as_admin, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 100)  # in production
    html = as_manager.get(f"/orders/{order.id}/edit").text
    payments = html.split(">Payments</h2>")[0].rsplit("<fieldset", 1)[1]
    assert payments.lstrip().startswith("disabled") and 'data-charge="vat"' in html.split(">Payments</h2>")[1].split("</fieldset>")[0]
    as_manager.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")], vat_type="percent", vat_value="20"))
    assert not fresh(db, order.id).vat_enabled
    as_admin.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")], vat_type="percent", vat_value="20"))
    assert fresh(db, order.id).vat_amount == D("40.00")
    as_manager.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")]))  # kept
    assert fresh(db, order.id).vat_amount == D("40.00")
