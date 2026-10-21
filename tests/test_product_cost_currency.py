"""Product cost in any order currency (the order's currency is the main figure, the other one
underneath at today's ECB rate), and the 3% card fee only for suppliers outside the United
Kingdom (paid by card on Alibaba)."""
from datetime import date, timedelta
from decimal import Decimal as D
from html import unescape

from app.amazon_finance_models import AmazonFxRate
from app.models import PurchaseOrder
from app.services import landed_cost

from .test_ddp_cartons import form, packed
from .test_shipments import FBA_ID
from .test_super_admin_ddp import AMAZON_ADDRESS, STORE_ADDRESS, ddp_order


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def with_cartons(logged_in, db, currency="USD", country="China"):
    order, orange, orange_fr = ddp_order(logged_in, db)
    order.supplier.country = country
    db.commit()
    a, b = packed(orange, orange_fr)
    data = form(order, orange, orange_fr, [a, b], [("amazon_uk", [("a", 6)], AMAZON_ADDRESS, FBA_ID), ("private_uk", [("b", 8)], STORE_ADDRESS, "")],
                currency=currency)
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    return fresh(db, order.id), orange


def usd_rate_today(db, rate="0.80"):
    db.add(AmazonFxRate(currency="USD", date=date.today() - timedelta(days=1), rate_to_gbp=D(rate), source="ECB"))
    db.commit()


def test_a_gbp_ddp_order_from_a_uk_supplier_has_no_card_fee(logged_in, db):
    order, orange = with_cartons(logged_in, db, currency="GBP", country="United Kingdom")
    usd_rate_today(db)
    costs = {(c.leg.destination, c.sku.id): c for c in landed_cost.ddp_costs(order)}
    uk = costs[("amazon_uk", orange.id)]
    assert uk.currency == "GBP" and uk.complete and uk.no_card_fee and uk.card_fee == 0
    assert uk.total == D("2.00")  # 60 × £2 ÷ 60: no card fee
    page = unescape(logged_in.get("/products/cost").text)
    assert "Incomplete" not in page.split(f'data-destination-row="{orange.display_sku}|amazon_uk"')[1].split("</li>")[0]
    row = page.split(f'data-destination-row="{orange.display_sku}|amazon_uk"')[1].split("</li>")[0]
    # USD left (converted at today's rate, 1 USD = 0.80 GBP), GBP right (as paid, tagged).
    assert row.index("data-usd>$2.50") < row.index("data-gbp>£2.00") and "paid in GBP" in row.split("data-gbp>")[1]
    dialog = page.split(f'id="cost-o{order.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]
    assert "Card fee</td>" in dialog and "not applicable (UK supplier)" in dialog and "Card processing fee (3%)" not in dialog
    assert "data-breakdown-total>$2.50<" in dialog and "data-breakdown-total-gbp>£2.00<" in dialog and "paid in GBP" in dialog


def test_a_usd_order_from_a_chinese_supplier_pays_the_3_percent_card_fee(logged_in, db):
    order, orange = with_cartons(logged_in, db)
    usd_rate_today(db)
    uk = {(c.leg.destination, c.sku.id): c for c in landed_cost.ddp_costs(order)}[("amazon_uk", orange.id)]
    assert uk.currency == "USD" and not uk.no_card_fee and uk.card_fee_percent == 3
    assert uk.total == landed_cost.cents(D("2") * D("1.03"))  # $2.06
    page = unescape(logged_in.get("/products/cost").text)
    row = page.split(f'data-destination-row="{orange.display_sku}|amazon_uk"')[1].split("</li>")[0]
    assert row.index("data-usd>$2.06") < row.index("data-gbp>£1.65") and "col-start-1 -mt-0.5 leading-none\">" in row and "paid in USD" in row
    dialog = page.split(f'id="cost-o{order.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]
    assert "Card processing fee (3%)" in dialog and "not applicable" not in dialog


def test_gbp_costs_feed_profit_and_loss_as_they_are(db):
    from types import SimpleNamespace
    rates = landed_cost.Rates({}, {})
    gbp = SimpleNamespace(total=D("2.00"), day=date(2026, 10, 1), currency="GBP")
    usd = SimpleNamespace(total=D("2.00"), day=date(2026, 10, 1), currency="USD")
    assert landed_cost.to_gbp(rates, gbp) == (D("2.00"), "GBP 2.00")
    assert landed_cost.to_gbp(rates, usd) == (None, "")  # no rate: left out, never guessed
    rates = landed_cost.Rates({date(2026, 9, 30): D("0.80")})
    assert landed_cost.to_gbp(rates, usd)[0] == D("1.60")


def complete(logged_in, db, order):
    from .test_super_admin_ddp import receive_delivery
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "2026-10-10", "ddp_eta": "2026-11-20"})
    for d in list(fresh(db, order.id).ddp_destinations):
        receive_delivery(logged_in, fresh(db, order.id), d, [line.units for line in d.lines])
    logged_in.post(f"/orders/{order.id}/complete")
    logged_in.post(f"/orders/{order.id}/complete-shortfall", data={"reason": "Ten French bags were never made"})
    order = fresh(db, order.id)
    assert order.status == "completed"
    return order


def test_completed_ddp_orders_from_china_in_usd_and_the_uk_in_gbp_both_show(logged_in, db):
    china, orange = with_cartons(logged_in, db)
    china = complete(logged_in, db, china)
    rows = [c for c in landed_cost.all_costs(db) if c.order.id == china.id]
    assert {c.leg.destination for c in rows} == {"amazon_uk", "private_uk"} and all(c.complete for c in rows)
    uk = next(c for c in rows if c.leg.destination == "amazon_uk")
    assert uk.card_fee_percent == 3 and uk.total == D("2.06")
    page = unescape(logged_in.get("/products/cost").text)
    assert f"cost-o{china.id}-" in page and "Card processing fee (3%)" in page.split(f'id="cost-o{china.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]


def test_a_completed_gbp_ddp_order_from_a_uk_supplier_shows_with_no_card_fee(logged_in, db):
    order, orange = with_cartons(logged_in, db, currency="GBP", country="United Kingdom")
    order = complete(logged_in, db, order)
    uk = next(c for c in landed_cost.all_costs(db) if c.order.id == order.id and c.leg.destination == "amazon_uk")
    assert uk.no_card_fee and uk.total == D("2.00") and uk.currency == "GBP"
    dialog = unescape(logged_in.get("/products/cost").text).split(f'id="cost-o{order.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]
    assert "not applicable (UK supplier)" in dialog


def test_a_ddp_order_with_no_delivery_destination_yet_is_incomplete_not_missing(logged_in, db):
    from app.models import PurchaseOrder
    from .test_orders import add_supplier, make_order
    from .test_web import seed
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db, country="China"), orange, 100)
    order.incoterm = "DDP"
    db.commit()
    rows = landed_cost.ddp_costs(db.get(PurchaseOrder, order.id))
    assert [(c.leg.destination_label, c.units, c.missing) for c in rows] == [
        ("No delivery destination yet", 100, ["delivery destinations (add where the supplier delivers)", "carton details"][:1])]
    assert "Incomplete: missing delivery destinations" in unescape(logged_in.get("/products/cost").text)
