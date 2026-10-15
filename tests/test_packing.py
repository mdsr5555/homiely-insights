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
        key = packing.letter(n)
        if sku == "mixed":  # upc: [(sku, units in one carton)]
            for k, v in zip(columns, (key, "", "mixed", l, w, h, kg, cartons, "")):
                columns[k].append(str(v))
            data[f"ctmix-{key}-sku"] = [str(s.id) for s, _ in upc]
            data[f"ctmix-{key}-qty"] = [str(q) for _, q in upc]
            for s, q in upc:
                packed[s.id] = packed.get(s.id, 0) + cartons * q
            continue
        for k, v in zip(columns, (key, "", sku.id, l, w, h, kg, cartons, upc)):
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


def test_converting_works_before_later_migrations_add_their_columns(logged_in, db):
    # Migration 0048 converts with today's models, on a database that doesn't have the columns
    # and tables later migrations add yet (0049: shipment_carton_items; 0050: misc charges). An upgrade from before
    # 0048 (or an empty database) must still work.
    from sqlalchemy import text

    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60}, cartons=[(3, 60, 40, 40, 12)])
    s = fresh(db, Shipment, shipment_id)
    for leg in s.legs:
        leg.contents.clear()
    s.carton_types.clear()
    db.commit()
    for table, column in (("shipment_legs", "misc_amount"), ("shipment_legs", "misc_description")):
        db.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
    db.execute(text("DROP TABLE shipment_carton_items"))
    db.expunge_all()
    report = packing.convert_all(db)
    assert report[0].startswith("Shipment packing lists: 1 shipment(s) converted (totals unchanged)")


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
    # Not packed: a neutral count while typing; the error only on Save.
    second.locator("[data-type=upc]").fill("0")
    assert status.inner_text() == "740 of 750" and "text-red" not in status.get_attribute("class")
    assert page.locator("[data-problems]").is_hidden()
    second.locator("[data-type=upc]").fill("10")
    # Split type A across two destinations: "N of 37 left", live.
    leg = page.locator("[data-leg]").first
    leg.locator("[data-content-cartons]").first.fill("22")
    assert leg.locator("[data-content-left]").first.inner_text() == "15 of 37 left"
    assert "15 cartons of type A not yet allocated" in page.locator("[data-allocation-status]").inner_text()
    assert page.locator("[data-card=cartons] [data-check-note]").count() == 0  # nothing in Carton distribution
    # Save now: the problems listed at the top, each linking to its field; nothing was sent.
    page.locator("#shipment-form button:not([type=button])").last.click()
    problems = page.locator("[data-problems]")
    assert problems.is_visible() and "15 cartons of type A not yet allocated to a destination." in problems.inner_text()
    assert page.url.endswith(f"order_id={order.id}")
    # Allocating them clears it straight away (the counts follow the form, not the first look).
    page.locator("#add-leg").click()
    new_leg = page.locator("[data-leg]").nth(1)
    assert new_leg.locator("[data-content-cartons]").input_value() == "15"  # the cartons still left
    assert leg.locator("[data-content-left]").first.inner_text() == "0 of 37 left"
    assert page.locator("[data-allocation-status]").inner_text() == "Every carton is allocated ✓"
    assert "not yet allocated" not in problems.inner_text()
    new_leg.locator("[data-content-cartons]").fill("16")
    assert new_leg.locator("[data-content-left]").inner_text() == "1 more than its 37"  # neutral hint
    assert "Carton type A: 38 cartons across the destinations, but it has 37." in problems.inner_text()  # after a Save: live
    new_leg.locator("[data-content-cartons]").fill("15")
    assert "Carton type A" not in problems.inner_text()
    summary = page.locator("[data-packing-summary]").inner_text()
    assert summary.startswith("2 carton types · 38 cartons") and "kg" in summary and "m³" in summary
    assert page.locator("[data-summary-bar]").count() == 0  # no bar at the top any more
    assert page.locator("[data-card=freight] [data-sum-chargeable]").inner_text().endswith("kg")  # with the freight
    for width in (360, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width


def rugs_order(db):
    """150 grey + 150 white rugs (as RUG-FF-GR-L and RUG-FF-WH-L)."""
    grey, white, *_ = seed(db)
    order = make_order(db, add_supplier(db), grey, 150, status="ready_for_shipment")
    order.lines.append(PurchaseOrderLine(position=1, sku_id=white.id, units=150, unit_price=2))
    db.commit()
    return order, grey, white


RUGS = lambda grey, white, mix=None: [(grey, "40", "60", "40", "10", 7, 20), (white, "40", "60", "40", "10", 7, 20),  # noqa: E731
                                      ("mixed", "40", "40", "60", "10", 1, mix or [(white, 10), (grey, 10)])]


def test_the_rugs_mixed_carton_example(logged_in, db):
    order, grey, white = rugs_order(db)
    # The mixed carton goes to Private UK with 2 grey cartons; the rest to Amazon UK.
    data = packing_form(order, RUGS(grey, white), [("amazon_uk", [("A", 5), ("B", 7)]), ("private_uk", [("A", 2), ("C", 1)])])
    response = logged_in.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)[:600]
    shipment = fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))
    mixed = shipment.carton_types[2]
    assert mixed.mixed and mixed.sku_id is None and mixed.units == 20
    assert mixed.label == f"C · Mixed (10× {white.display_sku} + 10× {grey.display_sku}) · 40×40×60"
    assert shipment.total_cartons == 15 and shipment.total_units == 300
    uk, private = shipment.legs
    assert {l.sku_id: l.units for l in uk.lines} == {grey.id: 100, white.id: 140}
    assert {l.sku_id: l.units for l in private.lines} == {grey.id: 50, white.id: 10}  # 2 x 20 grey + the mixed carton's share
    page = logged_in.get(f"/shipments/{shipment.id}").text
    assert f"Mixed: 10× {white.display_sku} + 10× {grey.display_sku}" in unescape(page)
    from app.services import asana
    comment = asana.shipment_comment(shipment, "Olivia", created=True)
    assert f"1 × C · Mixed (10× {white.display_sku} + 10× {grey.display_sku}) · 40×40×60 (20 units)" in comment
    form = logged_in.get(f"/shipments/{shipment.id}/edit").text
    assert '<option value="mixed" selected>Mixed SKUs</option>' in form and f'name="ctmix-t{mixed.id}-qty" value="10"' in form


def test_mixed_cartons_count_towards_each_sku_and_are_checked(logged_in, db):
    order, grey, white = rugs_order(db)
    short = RUGS(grey, white, [(white, 10), (grey, 5)])
    response = logged_in.post("/shipments/new", data=packing_form(order, short, [("amazon_uk", [("A", 7), ("B", 7), ("C", 1)])],
                                                                  ship={grey.id: 150, white.id: 150}))
    assert response.status_code == 400 and f"{grey.display_sku}: 145 of 150 units packed: 5 units not packed." in unescape(response.text)
    twice = RUGS(grey, white, [(grey, 10), (grey, 10)])
    response = logged_in.post("/shipments/new", data=packing_form(order, twice, [("amazon_uk", [("A", 7), ("B", 7), ("C", 1)])],
                                                                  ship={grey.id: 160, white.id: 140}))
    assert "each SKU once in a mixed carton" in unescape(response.text)
    assert db.scalar(select(Shipment)) is None


def test_the_agreement_packing_list_shows_mixed_contents(logged_in, db):
    from app.services import freight_agreement
    order, grey, white = rugs_order(db)
    response = logged_in.post("/shipments/new", data=packing_form(order, RUGS(grey, white), [("amazon_uk", [("A", 7), ("B", 7), ("C", 1)])]),
                              follow_redirects=False)
    shipment = fresh(db, Shipment, int(response.headers["location"].rsplit("/", 1)[1]))
    blocks = freight_agreement._packing_blocks(shipment, shipment.total_cartons, shipment.total_weight, shipment.total_cbm, shipment.total_units)
    packing_list = blocks[0].table
    assert packing_list.rows[2][:2] == ["C", f"Mixed: 10× {white.display_sku} + 10× {grey.display_sku}"] and packing_list.rows[2][5] == "20"
    assert packing_list.total[4] == "15" and packing_list.total[6] == "300"
    destination = next(b for b in blocks if b.subheading)
    mixed_row = next(row for row in destination.table.rows if row[0] == "C")
    assert mixed_row[4] == f"{white.display_sku} 10, {grey.display_sku} 10"  # its units per SKU


@pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
def test_mixed_cartons_in_the_form(browser_page, db):
    order, grey, white = rugs_order(db)
    add_forwarder(db)
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"http://localhost/shipments/new?order_id={order.id}")
    rows = page.locator("[data-type-row]")
    while rows.count() < 2:
        page.locator("#add-type").click()
    for n, (sku, cartons) in enumerate(((grey, "7"), (white, "7"))):
        row = rows.nth(n)
        row.locator("[data-type=sku]").select_option(str(sku.id))
        for key, value in {"length": "40", "width": "60", "height": "40", "weight": "10", "cartons": cartons, "upc": "20"}.items():
            row.locator(f"[data-type={key}]").fill(value)
    while rows.count() > 2:
        rows.last.locator("[data-remove-type]").click()
    page.locator("#add-type").click()
    mixed = rows.nth(2)
    mixed.locator("[data-type=sku]").select_option("mixed")
    assert mixed.locator("[data-mix]").is_visible() and mixed.locator("[data-upc-field]").is_hidden()
    for key, value in {"height": "60", "width": "40", "cartons": "1"}.items():
        mixed.locator(f"[data-type={key}]").fill(value)
    lines = mixed.locator("[data-mix-row]")
    lines.nth(0).locator("[data-mix-sku]").select_option(str(white.id))
    lines.nth(0).locator("[data-mix-qty]").fill("10")
    lines.nth(1).locator("[data-mix-sku]").select_option(str(grey.id))
    lines.nth(1).locator("[data-mix-qty]").fill("10")
    assert mixed.locator("[data-type-units]").inner_text() == "20"
    for sku in (grey, white):
        assert page.locator(f'[data-sku-check="{sku.id}"] [data-sku-status]').inner_text() == "150 of 150 ✓"
    assert page.locator("[data-packing-summary]").inner_text().startswith("3 carton types · 15 cartons")
    assert page.locator("[data-card=cartons] [data-check-note]").count() == 0
    # The mixed type in a destination: its label, and its units counted for both SKUs.
    leg = page.locator("[data-leg]").first
    leg.locator("[data-add-content]").click()
    select = leg.locator("[data-content-row]").last.locator("[data-content-type]")
    label = f"C · Mixed (10× {white.display_sku} + 10× {grey.display_sku}) · 40×40×60"
    assert label in select.inner_text()
    select.select_option(label=label)
    leg.locator("[data-content-row]").last.locator("[data-content-cartons]").fill("1")
    assert leg.locator("[data-content-row]").last.locator("[data-content-units]").inner_text() == "20 units"
    assert f"{white.display_sku}: " in leg.locator("[data-leg-skus]").inner_text()
    for width in (360, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
