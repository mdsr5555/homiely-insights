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
    assert "£2.00" in row and "≈ $2.50" in row  # £ main, ≈ $ underneath at today's rate (1 USD = 0.80 GBP)
    dialog = page.split(f'id="cost-o{order.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]
    assert "Card fee</td>" in dialog and "not applicable (UK supplier)" in dialog and "Card processing fee (3%)" not in dialog
    assert "£2.00" in dialog and "≈ $2.50 at today's ECB rate" in dialog and "$2.00" not in dialog.replace("≈ $", "")


def test_a_usd_order_from_a_chinese_supplier_pays_the_3_percent_card_fee(logged_in, db):
    order, orange = with_cartons(logged_in, db)
    usd_rate_today(db)
    uk = {(c.leg.destination, c.sku.id): c for c in landed_cost.ddp_costs(order)}[("amazon_uk", orange.id)]
    assert uk.currency == "USD" and not uk.no_card_fee and uk.card_fee_percent == 3
    assert uk.total == landed_cost.cents(D("2") * D("1.03"))  # $2.06
    page = unescape(logged_in.get("/products/cost").text)
    row = page.split(f'data-destination-row="{orange.display_sku}|amazon_uk"')[1].split("</li>")[0]
    assert "$2.06" in row and "≈ £1.65" in row  # $ main, ≈ £ underneath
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
