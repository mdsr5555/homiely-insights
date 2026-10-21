"""Orders' VAT and miscellaneous charges (Payments): off unless ticked; a % of the goods or a fixed
USD / GBP amount converted at the ECB rate on the order date; in the order total, the deposit and
balance, the order page, the Supplier Agreement (only when present) and the activity log; the
same locks as the other prices; landed costs include the misc charges but not VAT."""
from datetime import date
from decimal import Decimal as D
from html import unescape

from app.amazon_finance_models import AmazonFxRate
from app.models import CompanyProfile, PurchaseOrder
from app.services import agreement

from .test_orders import add_supplier, make_order, order_form, start_order
from .test_supplier_agreement import bread_baskets
from .test_web import seed


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def usd_rate(db, day=date(2026, 10, 2), rate="0.80"):
    """1 USD = 0.80 GBP (so 1 GBP = 1.25 USD), the working day before the order date."""
    db.add(AmazonFxRate(currency="USD", date=day, rate_to_gbp=D(rate), source="ECB"))
    db.commit()


def test_charges_are_off_until_ticked(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    for prefix in ("vat", "misc"):
        box = html.split(f'data-charge="{prefix}"')[1].split("</div>")[0]
        assert f'name="{prefix}_enabled" value="yes"  class' in box  # unticked
        assert 'data-charge-field hidden' in box and '<option value="percent" selected>%</option>' in box
    assert '<option value="USD"' in html and '<option value="GBP"' in html
    response = logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 100, "2.50")], vat_value="20"),
                              follow_redirects=False)
    assert response.status_code == 303
    order = fresh(db, order.id)
    assert not order.vat_enabled and order.vat_value is None and order.total_value == D("250")  # a value without the tick is ignored


def test_percent_vat_and_fixed_misc_go_into_the_total_deposit_and_balance(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    submit = f"/orders/{order.id}/submit"
    for fields, message in [
        ({"vat_enabled": "yes", "vat_value": ""}, "VAT: enter the percentage (or untick it)."),
        ({"vat_enabled": "yes", "vat_value": "120"}, "VAT: at most 100% of the goods."),
        ({"misc_enabled": "yes", "misc_type": "USD", "misc_value": "-5"}, "can't be negative"),
        ({"misc_enabled": "yes", "misc_type": "EUR", "misc_value": "5"}, "Miscellaneous charges: choose %, USD or GBP."),
    ]:
        response = logged_in.post(submit, data=order_form(supplier, [(orange, 100, "2.50")], **fields))
        assert response.status_code == 400 and message in unescape(response.text), message
    response = logged_in.post(submit, data=order_form(
        supplier, [(orange, 100, "2.50")], vat_enabled="yes", vat_type="percent", vat_value="20",
        misc_enabled="yes", misc_type="USD", misc_value="30", misc_description="Custom inserts"), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    # Goods 250 + VAT 20% of the goods 50 + misc 30 = 330; 30% deposit 99, balance 231.
    assert (order.vat_amount, order.misc_amount, order.total_value) == (D("50.00"), D("30.00"), D("330.00"))
    assert (order.deposit_amount, order.balance_amount) == (D("99.00"), D("231.00"))
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    vat = page.split('data-order-charge="vat"')[1].split("</div>")[0]
    misc = page.split('data-order-charge="misc"')[1].split("</div>")[0]
    assert "VAT" in vat and "20% of the goods" in vat and "$50.00" in vat
    assert "Miscellaneous charges: Custom inserts" in misc and "USD 30.00" in misc and "$30.00" in misc
    assert "$330.00" in page and "$99.00" in page and "$231.00" in page
    assert "→ 20% of the goods" in page and "→ USD 30.00" in page  # the activity log
    # The deposit is checked against the full total.
    response = logged_in.post(f"/orders/{order.id}/edit", data=order_form(
        supplier, [(orange, 100, "2.50")], vat_enabled="yes", vat_value="20", deposit_type="amount", deposit_value="331"))
    assert response.status_code == 400 and "The deposit can't be more than the order total." in unescape(response.text)


def test_a_gbp_amount_on_a_usd_order_is_converted_at_the_ecb_rate_on_the_order_date(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    data = order_form(supplier, [(orange, 100, "2.50")], order_date="03/10/2026", misc_enabled="yes", misc_type="GBP",
                      misc_value="100", misc_description="Moulds")
    response = logged_in.post(f"/orders/{order.id}/submit", data=data)
    assert response.status_code == 400 and "There's no ECB exchange rate for USD on or before 03/10/2026 yet" in unescape(response.text)
    usd_rate(db)  # Friday 02/10: the order date is a Saturday
    response = logged_in.post(f"/orders/{order.id}/submit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    assert (order.misc_value, order.misc_converted, order.misc_rate, order.misc_rate_date) == (D("100"), D("125.00"), D("1.25"), date(2026, 10, 2))
    assert order.misc_amount == D("125.00") and order.total_value == D("375.00")
    text = "GBP 100.00 (USD 125.00 at the ECB rate 1.2500, 02/10/2026)"
    assert text in unescape(logged_in.get(f"/orders/{order.id}").text)  # both shown
    # A GBP order with a USD amount: the other way round.
    order.currency = "GBP"
    db.commit()
    data.update(currency="GBP", misc_type="USD", misc_value="125")
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    assert fresh(db, order.id).misc_amount == D("100.00")
    # The form gets the rates for its live total.
    assert '"USD": {"2026-10-02": 0.8}' in logged_in.get(f"/orders/{order.id}/edit").text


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
    order.misc_enabled, order.misc_type, order.misc_value, order.misc_description = True, "USD", D("40"), "Moulds"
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
    as_manager.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")], vat_enabled="yes", vat_value="20"))
    assert not fresh(db, order.id).vat_enabled
    as_admin.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")], vat_enabled="yes", vat_value="20"))
    assert fresh(db, order.id).vat_amount == D("40.00")
    # An inventory manager's later save keeps them.
    as_manager.post(f"/orders/{order.id}/edit", data=order_form(supplier, [(orange, 100, "2")]))
    assert fresh(db, order.id).vat_amount == D("40.00")
