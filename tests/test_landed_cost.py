"""Landed unit cost (Products -> Product cost): the Garden Edging example to the cent, splits for
several SKUs and mixed cartons, missing inputs, grouping by SKU with each destination's
history, 2 decimals, the fixed 3% card fee, GBP at the ECB rate (today's on the page, the shipment
date's in Profit & Loss); miscellaneous charges per destination; and who may see and change what."""
import os
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from html import unescape

import pytest
from sqlalchemy import select

from app.amazon_finance_models import AmazonFxRate
from app.models import CompanyProfile, PurchaseOrderLine, Shipment
from app.services import freight, landed_cost

from .conftest import log_in, make_user, new_client
from .test_order_browser import browser_page  # noqa: F401  (a fixture)
from .test_orders import add_supplier, make_order
from .test_packing import packing_form
from .test_shipments import fresh
from .test_web import seed

GARDEN = [("private_uk", "1.18", None), ("amazon_uk", "1.06", ("60", "Amazon UK handling")), ("amazon_fr", "1.25", ("90", "Amazon FR handling fee"))]


def garden_edging(logged_in, db, rates=GARDEN):
    """300 units at $2.80 ($840); supplier -> forwarder $160; one shipment, 3 destinations of
    100 units in 10 cartons of 59×30×60 cm at 22 kg; rates and misc charges as given."""
    sku, *_ = seed(db)
    order = make_order(db, add_supplier(db), sku, 300, status="ready_for_shipment")
    order.lines[0].unit_price = D("2.80")
    db.add(db.get(CompanyProfile, 1) or CompanyProfile(id=1, legal_name="Shopping Centre Limited"))
    db.commit()
    letters = "ABC"
    types = [(sku, "59", "30", "60", "22", 10, 10)] * len(rates)
    fields = {"refined_form": "1", "transport_mode": "sea", "pickup_required": "yes", "origin_address": "Ningbo factory, Ningbo, China",
              "pickup_fee_value": "160", "pickup_fee_type": "fixed", "payment_choice": "before_shipment",
              "platform_fee_value": "0", "platform_fee_type": "fixed"}
    for i, (destination, rate, misc) in enumerate(rates):
        fields[f"leg-{i}-rate_per_kg"] = rate
        fields[f"leg-{i}-misc_on"] = "yes" if misc else "no"
        if misc:
            fields[f"leg-{i}-misc_amount"], fields[f"leg-{i}-misc_description"] = misc
    data = packing_form(order, types, [(d, [(letters[i], 10)]) for i, (d, _, _) in enumerate(rates)], **fields)
    response = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)[:800]
    return fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1])), sku


def test_the_garden_edging_example_to_the_cent(logged_in, db):
    shipment, sku = garden_edging(logged_in, db)
    costs = {c.leg.destination: c for c in landed_cost.shipment_costs(shipment, D("3"))}
    for c in costs.values():
        assert (c.units, c.inventory_cost, c.gross_kg, c.volumetric_kg, c.chargeable_kg) == (100, D("280.00"), D("220.00"), D("177.00"), D("220.00"))
        assert c.supplier_to_forwarder.quantize(D("0.01")) == D("53.33") and c.unit_manufacturing == D("2.8")
    assert costs["private_uk"].freight == D("259.60") and costs["amazon_uk"].destination_misc == D("60.00")
    assert {d: c.total for d, c in costs.items()} == {"private_uk": D("6.11"), "amazon_uk": D("6.45"), "amazon_fr": D("7.19")}
    # The page: the three, each with its breakdown.
    page = unescape(logged_in.get("/products/cost").text)
    for amount in ("$6.11", "$6.45", "$7.19"):
        assert amount in page
    assert "Shipping, forwarder → destination (share)" in page and "$259.60" in page and "Amazon FR handling fee" in page


def test_misc_charges_are_in_every_total_and_only_shown_where_present(logged_in, db):
    from app.services import asana, freight_agreement
    from app.services.activity import shipment_snapshot
    shipment, _ = garden_edging(logged_in, db)
    summary = freight.summary(shipment)
    assert summary["misc"] == D("150.00") and summary["total"] == summary["freight"] + D("150.00") + summary["pickup"] + summary["platform"]
    blocks = freight_agreement._packing_blocks(shipment, shipment.total_cartons, shipment.total_weight, shipment.total_cbm, shipment.total_units)
    destinations = {b.subheading: dict(b.pairs) for b in blocks if b.subheading}
    assert "Miscellaneous charges" not in destinations["Destination 1: Private UK"]
    assert destinations["Destination 3: Amazon FR"]["Miscellaneous charges"] == "USD 90.00 (Amazon FR handling fee)"
    assert "Miscellaneous charges: USD 60.00 (Amazon UK handling)" in asana.shipment_comment(shipment, "Olivia", created=True)
    snap = shipment_snapshot(shipment)
    assert snap["Leg 3 (Amazon FR) miscellaneous charges"] == "90.00 USD (Amazon FR handling fee)"
    form = logged_in.get(f"/shipments/{shipment.id}/edit").text
    assert 'name="leg-2-misc_amount" value="90.00"' in form and 'name="leg-0-misc_amount" value=""' in form


def test_a_destination_with_several_skus_splits_by_chargeable_weight(logged_in, db):
    big, small, *_ = seed(db)
    order = make_order(db, add_supplier(db), big, 100, status="ready_for_shipment")
    order.lines.append(PurchaseOrderLine(position=1, sku_id=small.id, units=100, unit_price=D("1.00")))
    order.lines[0].unit_price = D("2.00")
    db.commit()
    # Big: 5 cartons of 60×40×40 at 12 kg (16 kg volumetric each); small: 2 cartons of 50×30×30 at 20 kg.
    types = [(big, "60", "40", "40", "12", 5, 20), (small, "50", "30", "30", "20", 2, 50)]
    data = packing_form(order, types, [("amazon_uk", [("A", 5), ("B", 2)])], **{"leg-0-rate_per_kg": "2"})
    shipment = fresh(db, Shipment, int(logged_in.post("/shipments/new", data=data, follow_redirects=False).headers["location"].rsplit("/", 1)[1]))
    costs = {c.sku.id: c for c in landed_cost.shipment_costs(shipment, D("0"))}
    big_weight, small_weight = D("16") * 5, D("20") * 2  # each carton type's higher of gross and volumetric
    assert costs[big.id].share == big_weight / (big_weight + small_weight)
    leg_freight = freight.leg_cost(shipment.legs[0]).cost
    assert costs[big.id].freight + costs[small.id].freight == leg_freight
    assert costs[big.id].unit_price == D("2.00") and costs[small.id].unit_price == D("1.00")  # each its own


def test_mixed_cartons_split_by_the_units_inside(logged_in, db):
    from .test_packing import RUGS, rugs_order
    order, grey, white = rugs_order(db)
    for line in order.lines:
        line.unit_price = D("3.00")
    db.commit()
    data = packing_form(order, RUGS(grey, white), [("amazon_uk", [("A", 7), ("B", 7), ("C", 1)])], **{"leg-0-rate_per_kg": "1"})
    shipment = fresh(db, Shipment, int(logged_in.post("/shipments/new", data=data, follow_redirects=False).headers["location"].rsplit("/", 1)[1]))
    costs = {c.sku.id: c for c in landed_cost.shipment_costs(shipment, D("0"))}
    # Same cartons for both, and the mixed carton halved: equal shares.
    assert costs[grey.id].share == costs[white.id].share == D("0.5") and costs[grey.id].units == costs[white.id].units == 150


def test_missing_inputs_show_incomplete_not_a_wrong_number(logged_in, db):
    shipment, sku = garden_edging(logged_in, db, rates=[("amazon_uk", "", None)])
    [cost] = landed_cost.shipment_costs(shipment, D("3"))
    assert cost.total is None and cost.missing == ["rate/kg"]
    page = unescape(logged_in.get("/products/cost").text)
    assert "Incomplete: missing rate/kg" in page and "data-cost-usd" not in page


def second_order(logged_in, db, sku, rate="2.00", units=100):
    """Another order of the same SKU, shipped to Amazon UK at another rate (a repeat order)."""
    order = make_order(db, add_supplier(db), sku, units, status="ready_for_shipment")
    order.lines[0].unit_price = D("2.80")
    db.commit()
    data = packing_form(order, [(sku, "59", "30", "60", "22", 10, 10)], [("amazon_uk", [("A", 10)])], **{"leg-0-rate_per_kg": rate})
    return fresh(db, Shipment, int(logged_in.post("/shipments/new", data=data, follow_redirects=False).headers["location"].rsplit("/", 1)[1]))


def add_rate(db, day, rate):
    db.add(AmazonFxRate(currency="USD", date=day, rate_to_gbp=D(rate), source="ECB"))
    db.commit()


def test_one_group_per_sku_a_row_per_destination_and_its_history(logged_in, db):
    first, sku = garden_edging(logged_in, db)
    second = second_order(logged_in, db, sku)
    page = unescape(logged_in.get("/products/cost").text)
    # The SKU once, as the group's header; a row per destination, in the usual order.
    assert page.count("data-sku-group=") == 1 and page.count("data-group-sku") == 1
    assert re.findall(r'data-destination-row="[^|]+\|(\w+)"', page) == ["amazon_uk", "amazon_fr", "private_uk"]
    [group] = landed_cost.grouped(landed_cost.all_costs(db))
    uk = group.rows[0]
    # Amazon UK: the newest first (the repeat order), with the change against the previous order.
    assert [c.shipment.id for c in uk.entries] == [second.id, first.id] and uk.earlier == 1
    assert uk.latest.total > D("6.45") and uk.change == (uk.latest.total - D("6.45")) / D("6.45") * 100
    row = page[page.index('data-destination-row="' + sku.display_sku + '|amazon_uk"'):page.index('data-destination-row="' + sku.display_sku + '|amazon_fr"')]
    assert f"↑ {uk.change:.1f}%" in row and "1 earlier entry" in row and second.shipment_number in row
    assert re.findall(r'data-history-entry="([^"]+)"', row) == [second.shipment_number, first.shipment_number]
    fr = page[page.index('data-destination-row="' + sku.display_sku + '|amazon_fr"'):]
    assert "No earlier entries" in fr[:fr.index("data-history>")] and "data-change" not in fr[:fr.index("data-history>")]
    # Search as you type and the destination filter; no SKU filter, no history toggle, no sorting.
    only_fr = unescape(logged_in.get("/products/cost", params={"q": sku.display_sku.lower(), "destination": "amazon_fr"}).text)
    assert re.findall(r'data-destination-row="[^|]+\|(\w+)"', only_fr) == ["amazon_fr"]
    assert "Nothing matches." in logged_in.get("/products/cost", params={"q": "no-such-sku"}).text
    assert 'name="history"' not in page and 'name="sku"' not in page and "sort=" not in page


def test_one_group_per_sku_code_even_across_sku_records(logged_in, db):
    # The same code on two records (the Amazon listing's SKU and the catalogue's own, from
    # different orders, with different titles): one group, one row per destination, one history.
    from app.models import Sku
    from app.services import catalogue
    first, amazon_sku = garden_edging(logged_in, db)
    variant = catalogue.save_variant(db, dict(master_sku=amazon_sku.seller_sku, name="Garden edging, another title"), None)
    own = db.scalar(select(Sku).where(Sku.master_variant_id == variant.id, Sku.catalogue_only.is_(True)))
    own.title = "Garden edging, another title"
    db.commit()
    assert own.id != amazon_sku.id and own.display_sku == amazon_sku.display_sku and own.title != amazon_sku.title
    second = second_order(logged_in, db, own)
    page = unescape(logged_in.get("/products/cost").text)
    assert page.count("data-sku-group=") == 1 and page.count("data-group-sku") == 1
    assert re.findall(r'data-destination-row="[^|]+\|(\w+)"', page) == ["amazon_uk", "amazon_fr", "private_uk"]
    [group] = landed_cost.grouped(landed_cost.all_costs(db))
    assert group.sku.id == own.id  # the newest one's picture and title head the group
    assert [c.shipment.id for c in group.rows[0].entries] == [second.id, first.id]
    assert group.rows[0].change is not None
    for q in ("another title", amazon_sku.title.lower()):  # either record's title finds it
        assert logged_in.get("/products/cost", params={"q": q}).text.count("data-sku-group=") == 1


def test_amounts_weights_and_rates_show_two_decimals(logged_in, db):
    shipment, sku = garden_edging(logged_in, db)
    shipment.order.lines[0].unit_price = D("2.80333")  # a price with more decimals than cents
    db.commit()
    page = unescape(logged_in.get("/products/cost").text)
    values = re.findall(r"data-breakdown-(?:value|usd)>([^<]*)<", page)
    money = [v for v in values if v.startswith("$")]
    assert money and all(re.fullmatch(r"\$[\d,]+\.\d{2}", v) for v in money), money
    assert "$2.80" in values and not re.search(r"\d\.\d{3,}", " ".join(values))  # never 3+ decimals
    assert all(re.fullmatch(r"[\d,]+\.\d{2} kg", v) for v in values if v.endswith(" kg") and "," not in v)
    assert not re.search(r"\$[\d,]+\.\d{3,}", page)
    # Full precision inside: the unit cost is worked out before rounding.
    [cost] = [c for c in landed_cost.all_costs(db) if c.leg.destination == "amazon_uk"]
    assert cost.unit_price == D("2.80333") and cost.total == ((cost.unit_manufacturing + cost.unit_shipping) * D("1.03")).quantize(D("0.01"))


def test_the_card_fee_is_a_fixed_three_percent_with_no_settings(logged_in, db):
    garden_edging(logged_in, db)
    [cost] = [c for c in landed_cost.all_costs(db) if c.leg.destination == "private_uk"]
    assert cost.card_fee_percent == landed_cost.CARD_FEE_PERCENT == D("3")
    assert cost.card_fee == (cost.unit_manufacturing + cost.unit_shipping) * D("0.03")
    page = unescape(logged_in.get("/products/cost").text)
    assert "Card processing fee (3%)" in page and f"${cost.card_fee.quantize(D('0.01'))}" in page
    assert "data-cost-settings" not in page and "card_fee_percent" not in page and "Save settings" not in page
    assert "usd_to_gbp" not in page and "Save rate" not in page and "rate not entered" not in page
    # The old settings and rate forms are gone: nothing changes the fee or stores a rate.
    logged_in.post("/products/cost/settings", data={"card_fee_percent": "10"})
    assert logged_in.post("/products/cost/rate/1", data={"usd_to_gbp": "0.8"}).status_code in (404, 405)
    assert [c.total for c in landed_cost.all_costs(db) if c.leg.destination == "private_uk"] == [D("6.11")]


def test_gbp_at_todays_ecb_rate_or_usd_only(logged_in, db):
    garden_edging(logged_in, db)
    # No rate (the worker hasn't fetched one, or the ECB was unreachable): USD only, no error.
    page = unescape(logged_in.get("/products/cost").text)
    gbp = lambda p: p.split("data-cost-main")[1].split("data-gbp>")[1].split("<")[0]  # noqa: E731
    assert "$6.45" in page and gbp(page) == "–" and "No ECB rate from the last week yet" in page
    # A rate older than a week isn't today's: still USD only.
    add_rate(db, date.today() - timedelta(days=20), "0.5")
    assert gbp(unescape(logged_in.get("/products/cost").text)) == "–"
    # Today's (or the last working day's) rate: GBP shown, nothing saved.
    day = date.today() - timedelta(days=1)
    add_rate(db, day, "0.7954")
    page = unescape(logged_in.get("/products/cost").text)
    assert f"1 USD = 0.80 GBP, ECB, {day:%d/%m/%Y}" in page
    assert gbp(page) == "£5.13"  # $6.45 × 0.7954, to the penny: USD left, GBP right
    assert "data-breakdown-total-gbp>£5.13<" in page  # in the Breakdown too


def test_the_worker_fetches_usd_rates_from_the_first_shipment(logged_in, db):
    from worker import finance_jobs
    shipment, _ = garden_edging(logged_in, db)
    asked = []

    def fetch(currency, start, end):
        asked.append((currency, start, end))
        return {start + timedelta(days=n): D("0.79") for n in range((end - start).days + 1)}
    assert finance_jobs._sync_usd_rates(fetch=fetch) >= 10
    # From the first shipment or order (orders' charges in another currency), whichever is first.
    first = min(shipment.created_at.date(), shipment.order.order_date)
    assert asked == [("USD", min(first, date.today()) - timedelta(days=10), date.today())]  # the rate before a weekend too
    db.expire_all()
    assert landed_cost.today_rate(db).usd_to_gbp == D("0.79")
    assert "data-gbp>£" in unescape(logged_in.get("/products/cost").text)
    finance_jobs._sync_usd_rates(fetch=lambda *a: (_ for _ in ()).throw(AssertionError("fetched again")))  # stored: not again
    from worker import main as worker_main
    assert worker_main.USD_RATES_HOUR == 16


def arrive(db, shipment, destination, day):
    """A destination's stock arrived (Delivered) on `day`."""
    from app.models import ShipmentLeg
    leg = next(l for l in db.get(Shipment, shipment.id).legs if l.destination == destination)
    leg.status, leg.delivered_at = "delivered", datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=12)
    db.commit()
    return leg


def test_profit_and_loss_uses_landed_costs_from_the_stocks_arrival(logged_in, db):
    from app.amazon_finance_models import AmazonFinancialEvent
    from app.models import ProductCost
    from app.services import catalogue, pnl
    from .test_simple_catalogue import link
    shipment, sku = garden_edging(logged_in, db)
    variant = catalogue.save_variant(db, dict(master_sku="EDGING", name="Garden edging"), None)
    link(db, sku, variant)
    day = date.today()
    db.add(AmazonFinancialEvent(posted_at=datetime.now(UTC), posted_date=day, marketplace="UK", event_type="Test", category="sales",
                                charge_type="Principal", seller_sku=sku.seller_sku, sku_id=sku.id, quantity=2, amount=D("30"),
                                currency="GBP", fx_rate=D("1"), amount_gbp=D("30")))
    db.commit()
    filters = pnl.Filters(day, day, vat="excl")
    assert pnl.build(db, filters).total.cogs == 0  # on its way: not a cost yet
    arrive(db, shipment, "amazon_uk", day)
    assert pnl.build(db, filters).total.cogs == 0  # arrived, but no ECB rate for the shipment's date yet: left out
    shipped = shipment.created_at.date()
    add_rate(db, shipped - timedelta(days=3), "0.8")  # the latest working day on or before the shipment date
    add_rate(db, shipped + timedelta(days=1), "0.5")  # later rates don't apply
    assert pnl.build(db, filters).total.cogs == D("6.45") * D("0.8") * 2  # Amazon UK's landed cost, in GBP
    # A sale before any stock had arrived, with no other cost known: the first landed cost, said so.
    earlier = day - timedelta(days=1)
    db.add(AmazonFinancialEvent(posted_at=datetime.now(UTC), posted_date=earlier, marketplace="UK", event_type="Test",
                                category="sales", charge_type="Principal", seller_sku=sku.seller_sku, sku_id=sku.id, quantity=1,
                                amount=D("15"), currency="GBP", fx_rate=D("1"), amount_gbp=D("15")))
    db.commit()
    report = pnl.build(db, pnl.Filters(earlier, earlier, vat="excl"))
    assert report.total.cogs == D("6.45") * D("0.8")
    assert "none had arrived by the sale" in next(iter(report.costs_used.values()))[0].notes
    db.add(ProductCost(variant_id=variant.id, unit_cost_gbp=D("4"), effective_from=day))
    db.commit()
    assert pnl.build(db, filters).total.cogs == D("8")  # a cost set by hand wins


@pytest.mark.parametrize("role,view,edit", [("super_admin", True, True), ("admin", True, False), ("inventory_manager", True, False),
                                            ("hr", False, False), ("read_only", False, False)])
def test_who_sees_and_changes_product_cost(db, role, view, edit):
    make_user(db, f"{role}@example.com", role=role)
    client = log_in(new_client(), f"{role}@example.com")
    page = client.get("/products/cost")
    assert page.status_code == (200 if view else 403)
    if view:
        content = page.text.split("data-products-tabs")[1].split("<script")[0]
        assert not re.search(r'<form[^>]*method="post"', content)  # read-only for everyone: nothing to save
    assert client.post("/products/cost/settings", data={"landed_costs_in_pnl": "yes"}, follow_redirects=False).status_code == (303 if edit else 403)
    if role in ("super_admin", "admin"):
        assert ('action="/products/cost/settings"' in client.get("/reports/product-costs").text) is edit


def test_inventory_managers_get_products_with_only_product_cost(db):
    make_user(db, "im@example.com", role="inventory_manager")
    client = log_in(new_client(), "im@example.com")
    for blocked in ("/catalogue", "/ebay", "/catalogue?view=review", "/products"):
        assert client.get(blocked).status_code == 403, blocked
    page = client.get("/products/cost").text
    tabs = page[page.index("data-products-tabs"):page.index("</nav>", page.index("data-products-tabs"))]
    assert re.findall(r">([^<>]+)</a>", tabs) == ["Product cost"]
    nav = client.get("/stock").text
    assert 'href="/products/cost"' in nav and ">Products</a>" in nav


@pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
def test_the_page_fits_a_phone_and_rows_expand(browser_page, logged_in, db):
    first, sku = garden_edging(logged_in, db)
    second_order(logged_in, db, sku)
    add_rate(db, date.today(), "0.7954")
    page = browser_page
    page.goto("http://localhost/products/cost")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360  # no sideways scrolling at 360 px
    history = page.locator(f'[data-destination-row="{sku.display_sku}|amazon_uk"] [data-history]')
    assert not history.is_visible()
    page.locator(f'[data-destination-row="{sku.display_sku}|amazon_uk"] [data-toggle-history]').click()
    assert history.is_visible() and history.locator("[data-history-entry]").count() == 2
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    if os.environ.get("HOMIELY_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["HOMIELY_SHOTS"], "cost-360.png"), full_page=True)
    page.locator(f'[data-destination-row="{sku.display_sku}|amazon_fr"] [data-open-breakdown]').first.click()
    dialog = page.locator("dialog[open]")
    assert dialog.is_visible() and "Card processing fee (3%)" in dialog.inner_text()
    assert dialog.evaluate("d => d.scrollWidth <= d.clientWidth")
    if os.environ.get("HOMIELY_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["HOMIELY_SHOTS"], "breakdown-360.png"))
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1280, "height": 900})
        page.screenshot(path=os.path.join(os.environ["HOMIELY_SHOTS"], "cost-1280.png"), full_page=True)


def test_the_product_cost_tab_says_prices_are_excluding_vat(logged_in, db):
    page = unescape(logged_in.get("/products/cost").text)
    note = page.split("data-ex-vat-note>")[1].split("</p>")[0]
    assert "All prices are excluding VAT." in note and "VAT, where paid, is shown in the Breakdown." in note
