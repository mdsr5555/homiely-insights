"""DDP orders' carton details (Move to production / Edit): the carton distribution, as on
shipments (carton types packing the order's units per SKU; each delivery destination takes
cartons of them), checked on Save; required (as on shipments). Each destination's gross
weight, CBM and chargeable weight; the DDP landed cost ((goods + order charges) ÷ units × 1.03,
delivery in the supplier's price, VAT left out), Incomplete until the carton details are in. And
the Alibaba order link field's size."""
from decimal import Decimal as D
from html import unescape

from app.models import PurchaseOrder
from app.services import landed_cost

from .test_orders import order_form
from .test_shipments import FBA_ID
from .test_super_admin_ddp import AMAZON_ADDRESS, STORE_ADDRESS, ddp_order, dest_fields, receive_delivery


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def types_fields(*types) -> dict:
    """Carton types as form fields: (key, sku | "mixed", L, W, H, kg, cartons, units per carton | [(sku, units)], id)."""
    data = {f"ct-{k}": [] for k in ("key", "id", "sku", "length", "width", "height", "weight", "cartons", "upc")}
    for key, sku, length, width, height, weight, cartons, upc, *rest in types:
        mixed = sku == "mixed"
        for name, value in (("key", key), ("id", str(rest[0]) if rest else ""), ("sku", "mixed" if mixed else str(sku.id)),
                            ("length", length), ("width", width), ("height", height), ("weight", weight), ("cartons", cartons),
                            ("upc", "" if mixed else upc)):
            data[f"ct-{name}"].append(str(value))
        if mixed:
            data[f"ctmix-{key}-sku"] = [str(s.id) for s, _ in upc]
            data[f"ctmix-{key}-qty"] = [str(n) for _, n in upc]
    return data


def destinations_with_cartons(*destinations) -> dict:
    """(destination, [(type key, cartons)], address, fba[, id])."""
    data = dest_fields(*[(d, {}, address, fba, *rest) for d, _, address, fba, *rest in destinations])
    for i, (_, contents, *_rest) in enumerate(destinations):
        data[f"dest-{i}-content-type"] = [k for k, _ in contents]
        data[f"dest-{i}-content-cartons"] = [str(n) for _, n in contents]
    return data


def form(order, orange, orange_fr, types, destinations, **fields):
    data = order_form(order.supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP", line_uk=["60", ""],
                      line_private=["40", "10"], **fields)
    data.update(types_fields(*types))
    data.update(destinations_with_cartons(*destinations))
    return data


def packed(orange, orange_fr):
    """A: 6 × 10 BPB-2P-O (50×40×30, 12 kg); B: 8 mixed cartons of 5 BPB-2P-O + 5 BPB-2P-O - Fr
    (60×40×40, 15 kg) = 100 and 40."""
    return [("a", orange, "50", "40", "30", "12", "6", "10"), ("b", "mixed", "60", "40", "40", "15", "8", [(orange, 5), (orange_fr, 5)])]


def without_cartons(order, orange, orange_fr, *destinations) -> dict:
    """The form with delivery destinations but no carton details (and no units: the form sends none)."""
    data = order_form(order.supplier, [(orange, 100, "2"), (orange_fr, 40, "2")], incoterm="DDP")
    data.update(destinations_with_cartons(*destinations))
    for key in [k for k in data if k.endswith("content-type") or k.endswith("content-cartons")]:
        data.pop(key)
    return data


def test_carton_details_are_required_and_older_orders_without_them_are_incomplete(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    assert len(order.ddp_carton_types) == 4 and all(d.contents for d in order.ddp_destinations)
    # Saved without carton details: refused, nothing changes.
    data = without_cartons(order, orange, orange_fr, ("amazon_uk", [], AMAZON_ADDRESS, FBA_ID, order.ddp_destinations[0].id),
                           ("private_uk", [], STORE_ADDRESS, "", order.ddp_destinations[1].id))
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert response.status_code == 400 and "Carton details: add the order's carton types" in unescape(response.text)
    assert len(fresh(db, order.id).ddp_carton_types) == 4
    # A DDP order saved before carton details were required (units typed, no cartons).
    for d in order.ddp_destinations:
        d.contents.clear()
    order.ddp_carton_types.clear()
    db.commit()
    order = fresh(db, order.id)
    costs = landed_cost.ddp_costs(order)
    assert {(c.leg.destination, c.sku.id, c.units) for c in costs} == {("amazon_uk", orange.id, 60), ("amazon_uk", orange_fr.id, 30),
                                                                       ("private_uk", orange.id, 40), ("private_uk", orange_fr.id, 10)}
    assert all(c.total is None and c.missing == ["carton details"] for c in costs)
    page = unescape(logged_in.get("/products/cost").text)
    assert "Incomplete: missing carton details" in page and "DDP" in page
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert "data-ddp-packing" in html and 'id="add-ddp-type"' in html and 'id="ddp-type-template"' in html
    assert html.count("data-type-row>") == 1  # only the template: none saved
    assert 'data-ddp-cartons hidden' in html and "data-ddp-units-block >" in html or "data-ddp-units-block>" in html
    assert "Carton details <span class=\"text-red-600\">*</span>" in html  # required


def test_ddp_carton_distribution_is_checked_on_save(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    edit = f"/orders/{order.id}/edit"
    uk = lambda contents: ("amazon_uk", contents, AMAZON_ADDRESS, FBA_ID)  # noqa: E731
    store = lambda contents: ("private_uk", contents, STORE_ADDRESS, "")  # noqa: E731
    a, b = packed(orange, orange_fr)
    saved = [t.id for t in order.ddp_carton_types]
    for types, destinations, message in [
        ([("a", orange, "50", "40", "30", "12", "5", "10"), b], [uk([("a", 5)]), store([("b", 8)])],
         "BPB-2P-O: 90 of 100 units packed: 10 units not packed."),
        ([("a", orange, "50", "40", "30", "12", "7", "10"), b], [uk([("a", 7)]), store([("b", 8)])],
         "BPB-2P-O: 110 units packed, more than the 100 on the order."),
        ([a, b], [uk([("a", 4)]), store([("b", 8)])], "2 cartons of type A not yet allocated to a destination."),
        ([a, b], [uk([("a", 6), ("b", 1)]), store([("b", 8)])], "Carton type B: 9 cartons across the destinations, but it has 8."),
        ([a, b], [uk([("a", 6)]), store([])], "Delivery destination 2: add its contents (cartons of a carton type), or remove it."),
        ([("a", orange, "", "40", "30", "12", "6", "10"), b], [uk([("a", 6)]), store([("b", 8)])], "Carton type A: enter the carton size"),
        ([a, ("b", "mixed", "60", "40", "40", "15", "8", [(orange, 5)])], [uk([("a", 6)]), store([("b", 8)])],
         "Carton type B: a mixed carton needs at least two SKUs"),
    ]:
        response = logged_in.post(edit, data=form(order, orange, orange_fr, types, destinations))
        assert response.status_code == 400 and message in unescape(response.text), message
    assert [t.id for t in fresh(db, order.id).ddp_carton_types] == saved  # nothing was saved

    response = logged_in.post(edit, data=form(order, orange, orange_fr, [a, b], [uk([("a", 6)]), store([("b", 8)])]),
                              follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    order = fresh(db, order.id)
    assert [(t.letter, t.sku_id, t.cartons, t.units_per_carton, [(i.sku_id, i.units) for i in t.items]) for t in order.ddp_carton_types] == [
        ("A", orange.id, 6, 10, []), ("B", None, 8, None, [(orange.id, 5), (orange_fr.id, 5)])]
    uk_row, store_row = order.ddp_destinations
    # Each destination's units follow from its cartons.
    assert [(line.sku_id, line.units) for line in uk_row.lines] == [(orange.id, 60)]
    assert sorted((line.sku_id, line.units) for line in store_row.lines) == sorted([(orange.id, 40), (orange_fr.id, 40)])
    # Gross weight, CBM and chargeable weight (per carton type: the higher of gross and L×W×H ÷ 6000).
    assert (uk_row.total_cartons, uk_row.gross_kg, uk_row.cbm) == (6, D("72.00"), D("0.360"))
    assert uk_row.chargeable_kg(6000) == D("72")  # 12 kg beats 10 kg volumetric
    assert store_row.chargeable_kg(6000) == D("16") * 8  # 60×40×40 ÷ 6000 = 16 kg beats 15 kg
    # The form shows them again, with each destination's cartons and no units boxes.
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert html.count("data-type-row>") == 3 and 'name="ct-id" value="' in html and "data-ddp-units-block hidden" in html
    assert html.count("data-ddp-content>") + html.count("data-ddp-content >") >= 2


def test_ddp_landed_cost_is_goods_and_charges_over_units_plus_the_card_fee(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    a, b = packed(orange, orange_fr)
    data = form(order, orange, orange_fr, [a, b], [("amazon_uk", [("a", 6)], AMAZON_ADDRESS, FBA_ID), ("private_uk", [("b", 8)], STORE_ADDRESS, "")],
                vat_type="percent", vat_value="20", misc_type="amount", misc_value="56")
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    order = fresh(db, order.id)
    costs = {(c.leg.destination, c.sku.id): c for c in landed_cost.ddp_costs(order)}
    uk = costs[("amazon_uk", orange.id)]
    # 60 units × $2 = $120; misc $56 × 60 / 140 units = $24; VAT (20% of $280 = $56) left out
    # (reclaimable, shown): its share is $24 too.
    assert (uk.inventory_cost, uk.order_misc, uk.vat) == (D("120"), D("24"), D("24"))
    assert uk.unit_shipping == 0 and uk.complete
    assert uk.total == landed_cost.cents((D("120") + D("24")) / 60 * D("1.03"))  # $2.47
    assert (uk.gross_kg, uk.chargeable_kg, uk.cbm) == (D("72.00"), D("72"), D("0.360"))
    page = unescape(logged_in.get("/products/cost").text)
    dialog = page.split(f'id="cost-o{order.id}-{uk.leg.id}-{orange.id}"')[1].split("</dialog>")[0]
    for text in ["None: DDP, the supplier delivers", "Delivery (DDP: in the supplier's price)", "Order misc charges (share)",
                 "VAT paid to the supplier (per unit, its share)", "Total unit cost incl. VAT", "Chargeable weight (destination, ÷ 6000)",
                 "72.00 kg", "0.360 m³", "$2.47"]:
        assert text in dialog, text
    assert "Forwarder" not in dialog and "Rate / kg" not in dialog


def test_a_received_destination_keeps_its_cartons(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    a, b = packed(orange, orange_fr)
    destinations = [("amazon_uk", [("a", 6)], AMAZON_ADDRESS, FBA_ID), ("private_uk", [("b", 8)], STORE_ADDRESS, "")]
    assert logged_in.post(f"/orders/{order.id}/edit", data=form(order, orange, orange_fr, [a, b], destinations), follow_redirects=False).status_code == 303
    order = fresh(db, order.id)
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "2026-10-10", "ddp_eta": "2026-11-20"})
    uk_row = fresh(db, order.id).ddp_destinations[0]
    receive_delivery(logged_in, order, uk_row, [60])
    order = fresh(db, order.id)
    type_a = order.ddp_carton_types[0]
    keep = [("a", orange, "50", "40", "30", "12", "6", "10", type_a.id), ("b", "mixed", "60", "40", "40", "15", "8", [(orange, 5), (orange_fr, 5)], order.ddp_carton_types[1].id)]
    store = ("private_uk", [("b", 8)], STORE_ADDRESS, "", order.ddp_destinations[1].id)
    changed = [("a", orange, "55", "40", "30", "12", "6", "10", type_a.id), keep[1]]
    response = logged_in.post(f"/orders/{order.id}/edit", data=form(order, orange, orange_fr, changed, [store]))
    assert response.status_code == 400 and "is in a received destination" in unescape(response.text)
    response = logged_in.post(f"/orders/{order.id}/edit", data=form(order, orange, orange_fr, keep, [store]), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)  # the received destination's cartons still count
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert "data-ddp-received" in html and "6 × A · BPB-2P-O · 50×40×30 · 10/ctn" in unescape(html)


def test_alibaba_link_is_the_size_of_the_other_fields(logged_in, db):
    order, *_ = ddp_order(logged_in, db)
    html = logged_in.get(f"/orders/{order.id}/edit").text
    header = html.split("{# ---------------- Header")[0] if "{#" in html else html
    field = html.split("data-alibaba-field")[0].rsplit("<label", 1)[1] + "data-alibaba-field" + html.split("data-alibaba-field")[1].split("</label>")[0]
    assert "col-span" not in field.split(">")[0]  # one grid column, like the order date and currency
    alibaba_class = field.split('name="alibaba_url"')[1].split('class="')[1].split('"')[0]
    date_class = html.split('name="order_date"')[1].split('class="')[1].split('"')[0]
    assert alibaba_class == date_class.replace(" pr-10", "") or alibaba_class.split()[:6] == date_class.split()[:6]
    assert header is not None


def test_without_carton_details_a_destination_asks_for_no_units(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    for d in order.ddp_destinations:  # saved before carton details were required
        d.contents.clear()
    order.ddp_carton_types.clear()
    db.commit()
    html = logged_in.get(f"/orders/{order.id}/edit").text
    template = html.split('id="ddp-template"')[1].split("</template>")[0]
    assert "units-__i__" not in template and "data-ddp-units " not in template and "Its units come with the carton details" in template  # no units boxes
    saved = html.split('id="ddp-rows"')[1].split('id="ddp-template"')[0]
    assert "data-ddp-saved-units" in saved and "BPB-2P-O × 60" in saved  # saved earlier: shown, kept
    # Saving it again needs the carton details.
    data = without_cartons(order, orange, orange_fr, ("amazon_uk", [], AMAZON_ADDRESS, FBA_ID, order.ddp_destinations[0].id),
                           ("private_uk", [], STORE_ADDRESS, "", order.ddp_destinations[1].id))
    response = logged_in.post(f"/orders/{order.id}/edit", data=data)
    assert response.status_code == 400 and "Carton details: add the order's carton types" in unescape(response.text)
    # A destination with no units can't be marked received.
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "2026-10-10", "ddp_eta": "2026-11-20"})
    order = fresh(db, order.id)
    empty = order.ddp_destinations[1]
    empty.lines.clear()
    db.commit()
    page = unescape(receive_delivery(logged_in, fresh(db, order.id), fresh(db, order.id).ddp_destinations[1], []).text)
    assert "has no units yet: add the order's carton details (Edit) first." in page
