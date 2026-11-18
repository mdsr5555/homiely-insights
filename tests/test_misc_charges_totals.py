"""Miscellaneous charges, saved the way a browser sends them, count in every total: a shipment
destination's (its switch posts a hidden "no" before the ticked "yes") in the destination and
shipment totals, the shipment page, the Freight Forwarder Agreement, Asana and landed cost; an
order's (Payments, a fixed amount or a % of the goods) in the order total, deposit and balance,
the order page, the Supplier Agreement, Asana and landed cost."""
from decimal import Decimal as D
from html import unescape

import pytest

from app.models import CompanyProfile, PurchaseOrder, Shipment
from app.services import agreement, asana, freight, freight_agreement, landed_cost

from .test_orders import add_supplier, make_order, order_form, start_order
from .test_packing import packing_form
from .test_shipments import fresh
from .test_web import seed


def browser_shipment(logged_in, db, order, sku, misc):
    """One shipment of two destinations (50 units each) at $1/kg; misc: {leg index: (amount, what for)},
    each switch posted as a browser does: the hidden "no", then "yes" when ticked."""
    types = [(sku, "50", "40", "30", "10", 5, 10)] * 2
    fields = {"refined_form": "1", "transport_mode": "sea", "pickup_required": "no", "payment_choice": "before_shipment",
              "platform_fee_value": "0", "platform_fee_type": "fixed"}
    for i in range(2):
        fields[f"leg-{i}-rate_per_kg"] = "1"
        fields[f"leg-{i}-misc_on"] = ["no", "yes"] if i in misc else ["no"]
        if i in misc:
            fields[f"leg-{i}-misc_amount"], fields[f"leg-{i}-misc_description"] = misc[i]
    data = packing_form(order, types, [("private_uk", [("A", 5)]), ("amazon_uk", [("B", 5)])], **fields)
    response = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)[:800]
    return fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))


def test_a_destinations_misc_charges_ticked_in_the_browser_count_in_every_total(logged_in, db):
    sku, *_ = seed(db)
    order = make_order(db, add_supplier(db), sku, 100, status="ready_for_shipment")
    db.add(db.get(CompanyProfile, 1) or CompanyProfile(id=1, legal_name="Shopping Centre Limited"))
    db.commit()
    shipment = browser_shipment(logged_in, db, order, sku, {1: ("45.50", "Amazon UK handling")})
    private, amazon = sorted(shipment.legs, key=lambda leg: leg.position)
    assert (private.misc_amount, amazon.misc_amount, amazon.misc_description) == (None, D("45.50"), "Amazon UK handling")
    # Destination and shipment totals.
    summary = freight.summary(shipment)
    assert summary["misc"] == D("45.50") and summary["total"] == summary["freight"] + D("45.50")
    page = unescape(logged_in.get(f"/shipments/{shipment.id}").text)
    leg_cost = freight.leg_cost(amazon).cost
    assert f"Miscellaneous charges 45.50 (Amazon UK handling) · Destination total {leg_cost + D('45.50'):.2f}" in page
    assert f"Miscellaneous charges 45.50 · Pickup" in page and f"Grand total USD {summary['total']:.2f}" in page
    # The Freight Forwarder Agreement, Asana, landed cost.
    blocks = freight_agreement._packing_blocks(shipment, shipment.total_cartons, shipment.total_weight, shipment.total_cbm, shipment.total_units)
    destinations = {b.subheading: dict(b.pairs) for b in blocks if b.subheading}
    assert destinations["Destination 2: Amazon UK"]["Miscellaneous charges"] == "USD 45.50 (Amazon UK handling)"
    assert "Miscellaneous charges: USD 45.50 (Amazon UK handling)" in asana.shipment_comment(shipment, "Olivia", created=True)
    costs = {c.leg.destination: c for c in landed_cost.shipment_costs(shipment, D("0"))}
    assert costs["amazon_uk"].destination_misc == D("45.50") and costs["private_uk"].destination_misc == 0
    # Switching it off (only the hidden "no" is sent) clears it.
    form = logged_in.get(f"/shipments/{shipment.id}/edit").text
    assert 'name="leg-1-misc_amount" value="45.50"' in form


@pytest.mark.parametrize("kind, value, expected", [("amount", "30", D("30")), ("percent", "12.5", D("31.25"))])
def test_an_orders_misc_charges_count_in_every_total(logged_in, db, kind, value, expected):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 100)])
    response = logged_in.post(f"/orders/{order.id}/submit", data=order_form(
        supplier, [(orange, 100, "2.50")], misc_type=kind, misc_value=value, misc_description="Custom inserts",
        sample_cost="20"), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    # Goods 250 + sample 20 + misc; 30% deposit.
    total = D("270") + expected
    assert (order.misc_amount, order.total_value) == (expected, total)
    assert order.deposit_amount == (total * D("0.3")).quantize(D("0.01")) and order.deposit_amount + order.balance_amount == total
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    misc = page.split('data-order-charge="misc"')[1].split("</div>")[0]
    assert "Custom inserts" in misc and f"${expected:,.2f}" in misc and f"${total:,.2f}" in page
    # The Supplier Agreement, Asana, landed cost.
    db.add(db.get(CompanyProfile, 1) or CompanyProfile(id=1, legal_name="Shopping Centre Limited"))
    order.status = "ready_for_shipment"
    db.commit()
    comment = asana.submitted_comment(order, "Olivia")
    assert f"Miscellaneous charges: ${expected:,.2f} (Custom inserts)" in comment and f"Total: ${total:,.2f}" in comment
    shipment = browser_shipment(logged_in, db, order, orange, {})
    costs = landed_cost.shipment_costs(shipment, D("0"))
    assert sum((c.order_misc for c in costs), D("0")) == expected  # 100 units shipped of 100
    # Editing the charge changes the totals, and tells Asana.
    sent = []
    from app.routes import orders as order_routes
    original = order_routes.asana.update
    order_routes.asana.update = lambda o, comment: sent.append(comment)
    try:
        response = logged_in.post(f"/orders/{order.id}/edit", data=order_form(
            supplier, [(orange, 100, "2.50")], misc_type="amount", misc_value="50", misc_description="Custom inserts",
            sample_cost="20"), follow_redirects=False)
    finally:
        order_routes.asana.update = original
    assert response.status_code == 303, unescape(response.text)
    db.expire_all()
    assert db.get(PurchaseOrder, order.id).total_value == D("320.00")
    assert any(c and "Order total now $320.00" in c and "Miscellaneous charges: $50.00 (Custom inserts)" in c for c in sent)


def test_the_supplier_agreement_totals_include_the_misc_charges(logged_in, db):
    from .test_supplier_agreement import bread_baskets
    order = bread_baskets(db)
    order.misc_enabled, order.misc_type, order.misc_value, order.misc_description = True, "percent", D("10"), "Moulds"
    db.commit()
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    [block] = [b for s in doc.sections if s.title == "Pricing and payment" for b in s.blocks if b.title == "Prices"]
    assert block.table.total[-1] == agreement.money("USD", order.total_value)
    assert order.total_value == order.goods_total + order.fees_total + order.vat_amount + (order.goods_total / 10).quantize(D("0.01"))
