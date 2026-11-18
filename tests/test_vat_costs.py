"""Product costs and the VAT toggle: UK suppliers charge us VAT (the order's VAT field), Chinese
suppliers don't. Landed costs are kept excluding VAT with the VAT apart; the eBay Monthly report
and Amazon Profit & Loss use the cost including that VAT when "Including VAT" is chosen, and the
ex-VAT one otherwise. Costs typed by hand are excluding VAT, with VAT added (the product's latest
order's rate) when VAT is included."""
from datetime import date, timedelta
from decimal import Decimal as D
from html import unescape

from sqlalchemy import select

from app.models import CompanyProfile, ProductCost, Sku
from app.services import ebay_reports as er
from app.services import landed_cost
from app.services.product_costs import CostBook

from .test_ebay import configured  # noqa: F401
from .test_ebay_reports import MONTH, save, shop
from .test_orders import add_supplier, make_order
from .test_product_cost_currency import with_cartons


def local_sku(db, product):
    return db.scalar(select(Sku).where(Sku.catalogue_only.is_(True), Sku.master_variant_id == product.id))


def order_with_vat(db, product, percent="20", country="United Kingdom"):
    order = make_order(db, add_supplier(db, name=f"Supplier {percent}", country=country), local_sku(db, product), 100)
    if percent:
        order.vat_enabled, order.vat_type, order.vat_value = True, "percent", D(percent)
    order.currency = "GBP" if country == "United Kingdom" else "USD"
    db.commit()
    return order


def test_landed_cost_keeps_vat_apart_and_includes_it_on_request(logged_in, db):
    order, orange = with_cartons(logged_in, db, currency="GBP", country="United Kingdom")
    order.vat_enabled, order.vat_type, order.vat_value = True, "percent", D("20")
    db.commit()
    uk = {(c.leg.destination, c.sku.id): c for c in landed_cost.ddp_costs(order)}[("amazon_uk", orange.id)]
    # £2 a unit, VAT 20% of the goods: 40p a unit, kept apart.
    assert (uk.total, uk.unit_vat, uk.total_inc_vat) == (D("2.00"), D("0.4"), D("2.40"))
    rates = landed_cost.Rates({}, {})
    assert landed_cost.to_gbp(rates, uk)[0] == D("2.00") and landed_cost.to_gbp(rates, uk, include_vat=True)[0] == D("2.40")
    page = unescape(logged_in.get("/products/cost").text)
    row = page.split(f'data-destination-row="{orange.display_sku}|amazon_uk"')[1].split("</li>")[0]
    assert "data-gbp>£2.00" in row  # the tab shows the ex-VAT cost
    dialog = page.split(f'id="cost-o{order.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]
    assert "Total unit cost (excl. VAT)" in dialog and "VAT paid to the supplier" in dialog and "£0.40" in dialog
    assert "Total unit cost incl. VAT" in dialog and "£2.40" in dialog


def test_a_supplier_without_vat_costs_the_same_both_ways(logged_in, db):
    order, orange = with_cartons(logged_in, db)  # USD, China: no VAT
    uk = {(c.leg.destination, c.sku.id): c for c in landed_cost.ddp_costs(order)}[("amazon_uk", orange.id)]
    assert uk.unit_vat == 0 and uk.total_inc_vat == uk.total
    assert "data-breakdown-vat" not in unescape(logged_in.get("/products/cost").text)


def test_ebay_monthly_product_cost_follows_the_vat_toggle(logged_in, db, configured):
    a, rug = shop(logged_in, db)  # £5.00 typed before any order with VAT: the same both ways
    order_with_vat(db, rug)  # the rug's latest order: a UK supplier, 20% VAT
    [row] = er.monthly(db, MONTH, "inc").rows
    assert row.unit_cost == D("5.00") and row.vat_rate == D("0.2")  # a month's cost stays as it was chosen
    # Typed with VAT included, converted with the latest order's 20%: £7.20 incl. is £6.00 excl.
    save(logged_in, {rug.id: "7.20"}, vat="inc")
    db.expire_all()
    chosen = er.month_costs(db, MONTH)[rug.id]
    assert (chosen.unit_cost_ex, chosen.unit_cost_inc) == (D("6.00"), D("7.20"))
    assert er.monthly(db, MONTH, "ex").rows[0].unit_cost == D("6.00")
    assert er.monthly(db, MONTH, "inc").rows[0].unit_cost == D("7.20")
    page = unescape(logged_in.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m")}).text)
    box = page.split(f'name="cost-{rug.id}"')[1].split("</td>")[0]
    assert 'value="7.20"' in box and "incl. VAT 20%" in box
    excl = unescape(logged_in.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m"), "vat": "ex"}).text)
    assert 'value="6.00"' in excl.split(f'name="cost-{rug.id}"')[1][:200]  # the box follows the VAT switch
    # Typed excluding VAT: £6.50 excl. is £7.80 incl.
    save(logged_in, {rug.id: "6.50"}, vat="ex")
    db.expire_all()
    chosen = er.month_costs(db, MONTH)[rug.id]
    assert (chosen.unit_cost_ex, chosen.unit_cost_inc) == (D("6.50"), D("7.80"))


def test_ebay_monthly_cost_from_a_supplier_without_vat_is_the_same_both_ways(logged_in, db, configured):
    a, rug = shop(logged_in, db)
    order_with_vat(db, rug, percent="", country="China")
    assert er.monthly(db, MONTH, "inc").rows[0].unit_cost == er.monthly(db, MONTH, "ex").rows[0].unit_cost == D("5.00")


def test_private_uk_landed_cost_in_the_ebay_report_with_and_without_vat(logged_in, db):
    order, orange = with_cartons(logged_in, db, currency="GBP", country="United Kingdom")
    order.vat_enabled, order.vat_type, order.vat_value = True, "percent", D("20")
    from .test_simple_catalogue import product
    rug = product(db, "SBC-01-ST-MS-BK")
    for line in order.lines:
        line.sku.master_variant_id = rug.id  # the order's SKUs belong to this master product
    from datetime import UTC, datetime
    for destination in order.ddp_destinations:
        destination.received_at = datetime.now(UTC)  # delivered: its stock has arrived
    db.commit()
    ex = er.landed_private_uk(db)[rug.id]
    inc = er.landed_private_uk(db, include_vat=True)[rug.id]
    assert {e[1] for e in ex} == {D("2.00")} and {e[1] for e in inc} == {D("2.40")}
    assert all("incl. VAT" in e[2] for e in inc)


def test_profit_and_loss_costs_follow_the_vat_toggle(db):
    from .test_simple_catalogue import product
    rug = product(db, "RUG-VAT")
    plain = product(db, "RUG-NOVAT")
    for p in (rug, plain):
        db.add(ProductCost(variant_id=p.id, unit_cost_gbp=D("4.16"), effective_from=date(2026, 1, 1)))
    db.add(CompanyProfile(id=1, legal_name="Shopping Centre Limited", landed_costs_in_pnl=False))
    db.commit()
    order_with_vat(db, rug)  # UK supplier, 20%
    order_with_vat(db, plain, percent="", country="China")
    day = date(2026, 10, 15)
    excl = landed_cost.with_landed(db, CostBook.load(db), "UK", include_vat=False)
    incl = landed_cost.with_landed(db, CostBook.load(db), "UK", include_vat=True)
    assert excl.cost(rug.id, day) == D("4.16") and incl.cost(rug.id, day) == D("4.99")  # £4.16 + 20%
    assert excl.cost(plain.id, day) == incl.cost(plain.id, day) == D("4.16")  # no VAT: the same
    assert "VAT 20%" in incl.entry(rug.id, day).notes
    assert incl.cost(rug.id, date(2025, 12, 31)) is None  # before the first cost: none, as before
    assert landed_cost.product_vat_rates(db) == {rug.id: D("0.2")}
    assert (date.today() - timedelta(days=1)) < date.today()
