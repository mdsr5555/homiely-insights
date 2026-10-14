"""The shipment packing list: carton types (SKU, size, gross weight, cartons, units per carton),
each destination's contents, the checks (every unit packed, every carton allocated, none twice),
what's worked out from it (units per SKU, weights and CBM per destination), weights to 2
decimals, the conversion of older shipments, and the Alibaba link's place on orders."""
import os
import re
from decimal import Decimal as D
from html import unescape

import pytest
from sqlalchemy import select

from app.models import PurchaseOrderLine, Shipment, ShipmentCartonType
from app.services import freight, packing

from .test_orders import add_supplier, make_order
from .test_shipments import DEFAULT_LEG_ETA, FBA_ID, STORE_ADDRESS, add_forwarder, big_order, create, fresh
from .test_web import seed
from .test_order_browser import browser_page  # noqa: F401  (a fixture)


def packing_form(order, types, legs, ship=None, **fields):
    """The new form's fields. types: [(sku, L, W, H, kg, cartons, units per carton)];
    legs: [(destination, [(type letter, cartons)])]; ship: {sku: units} (default: what's packed)."""
    from sqlalchemy.orm import object_session
    db = object_session(order)
    forwarder = db.scalar(select(add_forwarder.__globals__["Supplier"]).where(add_forwarder.__globals__["Supplier"].type == "forwarder")) or add_forwarder(db)
    data = {"order_id": str(order.id), "dispatch_date": "2026-10-05", "forwarder_id": str(forwarder.id)}
    columns = {k: [] for k in ("key", "id", "sku", "length", "width", "height", "weight", "cartons", "upc")}
    packed = {}
    for n, (sku, l, w, h, kg, cartons, upc) in enumerate(types):
        for k, v in zip(columns, (packing.letter(n), "", sku.id, l, w, h, kg, cartons, upc)):
            columns[k].append(str(v))
        packed[sku.id] = packed.get(sku.id, 0) + cartons * upc
    data.update({f"ct-{k}": v for k, v in columns.items()})
    for sku_id, units in (ship or {s.id: n for s, n in []} or packed).items():
        data[f"ship-{getattr(sku_id, 'id', sku_id)}"] = str(units)
    for i, (destination, contents) in enumerate(legs):
        p = f"leg-{i}-"
        data.update({p + "destination": destination, p + "id": "", p + "eta": DEFAULT_LEG_ETA,
                     p + "address": STORE_ADDRESS if destination == "private_uk" else ""})
        if destination in ("amazon_uk", "amazon_fr"):
            data[p + "fba"] = FBA_ID
        data[p + "content-type"] = [letter for letter, _ in contents]
        data[p + "content-cartons"] = [str(c) for _, c in contents]
    data.update(fields)
    return data


def one_sku_order(db, units=750):
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, units, status="ready_for_shipment")
    return order, orange


def test_the_750_unit_example(logged_in, db):
    order, sku = one_sku_order(db)
    types = [(sku, "14", "14", "60", "9.5", 37, 20), (sku, "14", "14", "35", "4.25", 1, 10)]
    data = packing_form(order, types, [("amazon_uk", [("A", 37), ("B", 1)])])
    response = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)[:500]
    shipment = fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))
    assert [(t.letter, t.cartons, t.units_per_carton, t.units) for t in shipment.carton_types] == [("A", 37, 20, 740), ("B", 1, 10, 10)]
    assert shipment.carton_types[0].label == f"A · {sku.display_sku} · 14×14×60 · 20/ctn"
    leg = shipment.legs[0]
    assert (leg.total_units, leg.total_cartons) == (750, 38) and [(l.sku_id, l.units) for l in leg.lines] == [(sku.id, 750)]
    assert leg.total_weight == D("37") * D("9.5") + D("4.25") == D("355.75")
    page = logged_in.get(f"/shipments/{shipment.id}").text
    assert "data-packing-list" in page and "14 × 14 × 60" in page and "355.75" in page


def test_every_unit_must_be_packed(logged_in, db):
    order, sku = one_sku_order(db)
    types = [(sku, "14", "14", "60", "9.5", 37, 20)]
    data = packing_form(order, types, [("amazon_uk", [("A", 37)])], ship={sku.id: 750})
    response = logged_in.post("/shipments/new", data=data)
    assert response.status_code == 400 and "740 of 750 units packed: 10 units not packed" in unescape(response.text)
    assert db.scalar(select(Shipment)) is None


def test_multi_sku_orders_split_across_destinations(logged_in, db):
    order, orange, orange_fr = big_order(db)
    types = [(orange, "60", "40", "40", "12", 5, 20), (orange_fr, "50", "30", "30", "8", 2, 20)]
    data = packing_form(order, types, [("amazon_uk", [("A", 3), ("B", 2)]), ("private_uk", [("A", 2)])])
    response = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)[:500]
    shipment = fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))
    uk, private = shipment.legs
    assert {l.sku_id: l.units for l in uk.lines} == {orange.id: 60, orange_fr.id: 40}
    assert {l.sku_id: l.units for l in private.lines} == {orange.id: 40}
    # Each destination's weights and CBM from its contents.
    assert (uk.total_cartons, uk.total_weight, uk.total_cbm) == (5, D("52.00"), D("0.378"))  # 3×12 + 2×8; 3×.096 + 2×.045
    cost = freight.leg_cost(uk)
    divisor = uk.volumetric_divisor or D("6000")
    assert cost.gross == D("52.00") and cost.volumetric == freight.kg((D("60") * 40 * 40 * 3 + D("50") * 30 * 30 * 2) / divisor)
    assert cost.calculated == D("64.00")  # per carton (posted without the refined fields): 3 × 16 + 2 × 8
    # Received / transit read the lines: unchanged machinery.
    assert shipment.total_units == 140


def test_over_allocation_and_unallocated_cartons_are_blocked(logged_in, db):
    order, orange, orange_fr = big_order(db)
    types = [(orange, "60", "40", "40", "12", 5, 20), (orange_fr, "50", "30", "30", "8", 2, 20)]
    over = logged_in.post("/shipments/new", data=packing_form(order, types, [("amazon_uk", [("A", 4), ("B", 2)]), ("private_uk", [("A", 2)])]))
    assert over.status_code == 400 and "Carton type A: 6 cartons across the destinations, but it has 5." in unescape(over.text)
    short = logged_in.post("/shipments/new", data=packing_form(order, types, [("amazon_uk", [("A", 3), ("B", 2)])]))
    assert short.status_code == 400 and "2 cartons of type A not yet allocated to a destination." in unescape(short.text)
    empty = logged_in.post("/shipments/new", data=packing_form(order, types, [("amazon_uk", [("A", 5), ("B", 2)]), ("private_uk", [])]))
    assert "Destination 2: add its contents" in unescape(empty.text)
    too_many = logged_in.post("/shipments/new", data=packing_form(order, [(orange, "60", "40", "40", "12", 6, 20)], [("amazon_uk", [("A", 6)])]))
    assert "more than the 100 left to ship" in unescape(too_many.text)  # the order's remaining units still apply
    assert db.scalar(select(Shipment)) is None
    # A failed save keeps what was typed.
    assert 'name="ct-cartons" value="5"' in over.text and 'name="leg-0-content-cartons" value="4"' in over.text


def test_weights_round_to_2_decimals_and_totals_add_up(logged_in, db):
    order, sku = one_sku_order(db, 100)
    types = [(sku, "60", "40", "40", "12.345", 3, 20), (sku, "60", "40", "40", "11.111", 2, 20)]
    data = packing_form(order, types, [("amazon_uk", [("A", 3)]), ("private_uk", [("B", 2)])],
                       **{"leg-0-agreed_chargeable_weight": "48.555", "leg-0-weight_manual": "yes", "refined_form": "1",
                          "pickup_required": "no", "payment_choice": "before_shipment", "platform_fee_value": "0", "platform_fee_type": "fixed"})
    response = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)[:500]
    shipment = fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))
    assert [t.weight_kg for t in shipment.carton_types] == [D("12.35"), D("11.11")]
    uk, private = shipment.legs
    assert uk.total_weight == D("37.05") and private.total_weight == D("22.22")
    assert shipment.total_weight == uk.total_weight + private.total_weight == D("59.27")
    assert uk.agreed_chargeable_weight == D("48.56")
    page = logged_in.get(f"/shipments/{shipment.id}").text
    assert "59.27" in page and "12.35" in page and not re.search(r"\d\.\d{3} kg", page)
    form = logged_in.get(f"/shipments/{shipment.id}/edit").text
    assert 'name="ct-weight" value="12.35"' in form and f'name="ct-id" value="{shipment.carton_types[0].id}"' in form
    from app.services import asana
    assert "37.05 kg" in asana.shipment_comment(shipment, "Olivia", created=True)


def test_editing_keeps_the_saved_carton_types(logged_in, db):
    order, sku = one_sku_order(db, 100)
    response = logged_in.post("/shipments/new", data=packing_form(order, [(sku, "60", "40", "40", "12", 5, 20)], [("amazon_uk", [("A", 5)])]),
                              follow_redirects=False)
    shipment = fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))
    type_id = shipment.carton_types[0].id
    data = packing_form(order, [(sku, "60", "40", "40", "12", 5, 20)], [("amazon_uk", [("A", 3)]), ("private_uk", [("A", 2)])])
    data["ct-id"], data["ct-key"] = [str(type_id)], [f"t{type_id}"]
    data["leg-0-content-type"], data["leg-1-content-type"] = [f"t{type_id}"], [f"t{type_id}"]
    data["leg-0-id"] = str(shipment.legs[0].id)
    assert logged_in.post(f"/shipments/{shipment.id}/edit", data=data, follow_redirects=False).status_code == 303
    shipment = fresh(db, Shipment, shipment.id)
    assert [t.id for t in shipment.carton_types] == [type_id]
    assert [(leg.destination, leg.total_units) for leg in shipment.legs] == [("amazon_uk", 60), ("private_uk", 40)]


def test_older_shipments_are_converted_with_totals_unchanged_or_listed(logged_in, db):
    order, orange, orange_fr = big_order(db)
    # Saved the old way: per destination, units per SKU and carton groups.
    simple = create(logged_in, order, {orange: 60}, cartons=[(3, 60, 40, 40, 12)])
    mixed = create(logged_in, order, {orange: 40, orange_fr: 40}, destination="amazon_fr", cartons=[(4, 60, 40, 40, 12)])
    for shipment_id in (simple, mixed):  # as they were before migration 0048
        s = fresh(db, Shipment, shipment_id)
        for leg in s.legs:
            leg.contents.clear()
        s.carton_types.clear()
        db.flush()
    db.commit()
    before = {s.id: (s.total_units, s.total_cartons, s.total_weight, s.total_cbm) for s in db.scalars(select(Shipment))}
    report = packing.convert_all(db)
    db.commit()
    assert report[0].startswith("Shipment packing lists: 1 shipment(s) converted (totals unchanged), 0 already had one, 1 left as they were")
    assert any("SH-2026-002" in line and "several SKUs" in line for line in report)
    db.expire_all()
    converted, flagged = db.get(Shipment, simple), db.get(Shipment, mixed)
    assert [(t.cartons, t.units_per_carton) for t in converted.carton_types] == [(3, 20)] and packing.reconciles(converted)
    assert flagged.carton_types == []
    for s in (converted, flagged):
        assert (s.total_units, s.total_cartons, s.total_weight, s.total_cbm) == before[s.id]  # nothing changed
    # The listed one opens with a carton type per carton size, units per carton to fill in.
    form = logged_in.get(f"/shipments/{mixed}/edit").text
    assert 'name="ct-cartons" value="4"' in form and 'name="ct-upc" value=""' in form


def test_the_alibaba_link_sits_with_supplier_date_and_currency(logged_in, db):
    order, orange, _ = big_order(db)
    order.status = "in_production"
    db.commit()
    form = logged_in.get(f"/orders/{order.id}/edit").text
    first = form.split("<section", 2)[1]  # the first section
    assert 'name="currency"' in first and 'name="order_date"' in first and 'name="alibaba_url"' in first
    assert form.index('name="alibaba_url"') < form.index(">Lines<") < form.index('name="customisation"')


@pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
def test_the_form_live_checks_and_layout(browser_page, db):
    order, sku = one_sku_order(db)
    line = order.lines[0]
    line.units_per_carton, line.carton_length_cm, line.carton_width_cm, line.carton_height_cm, line.carton_weight_kg = 20, 14, 14, 60, 9.5
    db.commit()
    add_forwarder(db)
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"http://localhost/shipments/new?order_id={order.id}")
    rows = page.locator("[data-type-row]")
    # Suggested: 37 cartons × 20 and 1 × 10 = 750, all to the one destination.
    assert rows.count() == 2
    status = page.locator(f'[data-sku-check="{sku.id}"] [data-sku-status]')
    assert status.inner_text() == "750 of 750 ✓"
    second = rows.nth(1)
    second.locator("[data-type=height]").fill("35")
    assert page.locator("[data-packing-summary]").inner_text().startswith("2 carton types · 38 cartons")
    # Not packed: shown, and saving waits.
    second.locator("[data-type=upc]").fill("0")
    assert status.inner_text() == "740 of 750: 10 units not packed"
    assert not page.evaluate("document.getElementById('shipment-form').checkValidity()")
    second.locator("[data-type=upc]").fill("10")
    # Split type A across two destinations: "N of 37 left", live.
    leg = page.locator("[data-leg]").first
    leg.locator("[data-content-cartons]").first.fill("22")
    assert leg.locator("[data-content-left]").first.inner_text() == "15 of 37 left"
    assert "15 cartons of type A not yet allocated" in page.locator("[data-allocation-status]").inner_text()
    assert not page.evaluate("document.getElementById('shipment-form').checkValidity()")
    page.locator("#add-leg").click()
    new_leg = page.locator("[data-leg]").nth(1)
    assert new_leg.locator("[data-content-cartons]").input_value() == "15"  # the cartons still left
    assert leg.locator("[data-content-left]").first.inner_text() == "0 of 37 left"
    assert page.locator("[data-allocation-status]").inner_text() == "Every carton is allocated ✓"
    new_leg.locator("[data-content-cartons]").fill("16")
    assert "too many" in new_leg.locator("[data-content-left]").inner_text()
    new_leg.locator("[data-content-cartons]").fill("15")
    assert page.locator("[data-sum-cartons]").inner_text() == "38" and page.locator("[data-sum-units]").inner_text() == "750"
    # The summary bar stays in view while scrolling (desktop) and folds on a phone; no sideways scroll.
    page.locator("[data-card=freight]").scroll_into_view_if_needed()
    assert page.locator("[data-summary-bar]").evaluate("e => e.getBoundingClientRect().top") <= 1
    for width in (360, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
    page.set_viewport_size({"width": 360, "height": 800})
    page.goto(f"http://localhost/shipments/new?order_id={order.id}")
    assert page.locator("[data-summary-bar]").get_attribute("open") is None
