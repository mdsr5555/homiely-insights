"""Landed unit cost (Products -> Product cost): the Garden Edging example to the cent, splits for
several SKUs and mixed cartons, missing inputs, latest vs history, GBP, the Profit & Loss
option; miscellaneous charges per destination; and who may see and change what."""
import re
from datetime import UTC, date, datetime
from decimal import Decimal as D
from html import unescape

import pytest
from sqlalchemy import select

from app.models import CompanyProfile, PurchaseOrderLine, Shipment
from app.services import freight, landed_cost

from .conftest import log_in, make_user, new_client
from .test_orders import add_supplier, make_order
from .test_packing import packing_form
from .test_shipments import fresh
from .test_web import seed

GARDEN = [("private_uk", "1.18", None), ("amazon_uk", "1.06", ("60", "Amazon UK handling")), ("amazon_fr", "1.25", ("90", "Amazon FR handling fee"))]


def garden_edging(logged_in, db, rates=GARDEN, card_fee="3"):
    """300 units at $2.80 ($840); supplier -> forwarder $160; one shipment, 3 destinations of
    100 units in 10 cartons of 59×30×60 cm at 22 kg; rates and misc charges as given."""
    sku, *_ = seed(db)
    order = make_order(db, add_supplier(db), sku, 300, status="ready_for_shipment")
    order.lines[0].unit_price = D("2.80")
    profile = db.get(CompanyProfile, 1) or CompanyProfile(id=1, legal_name="Shopping Centre Limited")
    profile.card_fee_percent = D(card_fee)
    db.add(profile)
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


def test_latest_by_default_history_on_request_and_gbp(logged_in, db):
    first, sku = garden_edging(logged_in, db, rates=[("amazon_uk", "1.06", None)])
    order = first.order
    order.lines[0].units = 600
    db.commit()
    data = packing_form(order, [(sku, "59", "30", "60", "22", 10, 10)], [("amazon_uk", [("A", 10)])], **{"leg-0-rate_per_kg": "2.00"})
    second = fresh(db, Shipment, int(logged_in.post("/shipments/new", data=data, follow_redirects=False).headers["location"].rsplit("/", 1)[1]))
    latest = logged_in.get("/products/cost").text
    assert latest.count("data-cost-row=") == 1 and second.shipment_number in latest
    history = logged_in.get("/products/cost?history=1").text
    assert history.count("data-cost-row=") == 2 and first.shipment_number in history
    assert "GBP: rate not entered" in latest
    assert logged_in.post(f"/products/cost/rate/{second.id}", data={"usd_to_gbp": "0.8"}, follow_redirects=False).status_code == 303
    db.expire_all()
    [cost] = [c for c in landed_cost.all_costs(db) if c.shipment.id == second.id]
    assert cost.total_gbp == (cost.total * D("0.8")).quantize(D("0.01"))
    assert f"£{cost.total_gbp:,.2f} at 0.8" in unescape(logged_in.get("/products/cost").text)
    filtered = logged_in.get("/products/cost", params={"q": sku.display_sku.lower(), "destination": "amazon_fr"}).text
    assert filtered.count("data-cost-row=") == 0


def test_profit_and_loss_can_use_landed_costs_and_manual_ones_win(logged_in, db):
    from app.amazon_finance_models import AmazonFinancialEvent
    from app.models import ProductCost
    from app.services import catalogue, pnl
    from .test_simple_catalogue import link
    shipment, sku = garden_edging(logged_in, db)
    shipment.usd_to_gbp = D("0.8")
    variant = catalogue.save_variant(db, dict(master_sku="EDGING", name="Garden edging"), None)
    link(db, sku, variant)
    day = date.today()
    db.add(AmazonFinancialEvent(posted_at=datetime.now(UTC), posted_date=day, marketplace="UK", event_type="Test", category="sales",
                                charge_type="Principal", seller_sku=sku.seller_sku, sku_id=sku.id, quantity=2, amount=D("30"),
                                currency="GBP", fx_rate=D("1"), amount_gbp=D("30")))
    db.commit()
    filters = pnl.Filters(day, day)
    assert pnl.build(db, filters).total.cogs == 0  # off: no cost
    assert logged_in.post("/products/cost/settings", data={"landed_costs_in_pnl": "yes"}, follow_redirects=False).status_code == 303
    assert pnl.build(db, filters).total.cogs == D("6.45") * D("0.8") * 2  # Amazon UK's landed cost, in GBP
    db.add(ProductCost(variant_id=variant.id, unit_cost_gbp=D("4"), effective_from=day))
    db.commit()
    assert pnl.build(db, filters).total.cogs == D("8")  # a manual cost wins
    assert "Use landed costs automatically" in logged_in.get("/reports/product-costs").text


@pytest.mark.parametrize("role,view,edit", [("super_admin", True, True), ("admin", True, False), ("inventory_manager", True, False),
                                            ("hr", False, False), ("read_only", False, False)])
def test_who_sees_and_changes_product_cost(db, role, view, edit):
    make_user(db, f"{role}@example.com", role=role)
    client = log_in(new_client(), f"{role}@example.com")
    page = client.get("/products/cost")
    assert page.status_code == (200 if view else 403)
    if view:
        assert ('action="/products/cost/settings"' in page.text) is edit
        assert ("data-read-only" in page.text) is not edit
    assert client.post("/products/cost/settings", data={"card_fee_percent": "4"}, follow_redirects=False).status_code == (303 if edit else 403)
    assert client.post("/products/cost/rate/1", data={"usd_to_gbp": "0.8"}).status_code in ((404,) if edit else (403,))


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
