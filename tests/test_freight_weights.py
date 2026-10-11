"""Destination weights: gross, CBM, volumetric by each destination's own method (sea ÷ 6000),
chargeable, server recalculation on save, pickup on/off, and fresh static scripts."""
import hashlib
import re
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from app.models import Shipment, Supplier
from app.services import freight

from .test_refined_forms import refined_form, save
from .test_shipments import big_order


def carton(n, l, w, h, kg):
    return NS(cartons=n, length_cm=D(l), width_cm=D(w), height_cm=D(h), weight_kg=D(kg))


def leg(method, *cartons, rate="2"):
    return NS(cartons=list(cartons), volumetric_divisor=freight.divisor_for(method), agreed_chargeable_weight=None,
              rate_per_kg=D(rate), chargeable_basis="total")


@pytest.mark.parametrize("method,divisor,volumetric", [
    ("sea", 6000, D("80")),    # L × W × H ÷ 6000, like air
    ("air", 6000, D("80")),
    ("rail", 3000, D("160")),
    ("truck", 3000, D("160")),
    ("road", 3000, D("160")),  # older shipments: counted as truck
])
def test_weights_follow_the_destination_method(method, divisor, volumetric):
    assert freight.divisor_for(method) == divisor
    cost = freight.leg_cost(leg(method, carton(5, 60, 40, 40, 12), carton(1, 60, 40, 40, 12)))
    # 6 cartons × 96,000 cm³ = 0.576 m³ … the first group alone is 0.48 m³.
    assert cost.gross == 72 and cost.cbm == D("0.576")
    assert cost.volumetric == volumetric * 6 / 5
    assert cost.calculated == max(cost.gross, cost.volumetric) == cost.chargeable
    assert cost.cost == freight.money(cost.chargeable * 2)


def test_express_and_configurable_divisors(monkeypatch):
    assert freight.divisors()["express"] == 5000
    from app import config
    settings = config.get_settings()
    monkeypatch.setattr(settings, "divisor_air", 5500)
    assert freight.divisor_for("air") == 5500


def test_the_server_recalculates_weights_and_ignores_posted_figures(logged_in, db):
    order, sku, _ = big_order(db)
    data = refined_form(order, sku, transport_mode="air")
    data.update({"leg-0-shipping_method": "rail", "leg-0-volumetric_divisor": "999999",
                 "leg-0-agreed_chargeable_weight": "1", "leg-0-weight_manual": "no"})
    s = db.get(Shipment, save(logged_in, data))
    first = s.legs[0]
    # Cartons (2 × 60×40×50, 10 kg) + (3 × 20×20×20, 30 kg): 0.264 m³; rail ÷ 3000 = 88 kg; gross 110.
    assert first.shipping_method == "rail" and first.volumetric_divisor == 3000
    assert first.agreed_chargeable_weight is None  # not typed by hand: the posted figure is ignored
    assert first.shipping_cost == D("550.00")  # 110 kg × USD 5
    # Changing the method recalculates; an unchanged method keeps the saved divisor.
    data["leg-0-id"] = str(first.id)
    data["leg-0-shipping_method"] = "sea"
    assert logged_in.post(f"/shipments/{s.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    first = db.get(Shipment, s.id).legs[0]
    assert first.volumetric_divisor == 6000 and first.shipping_cost == D("550.00")  # 44 kg volumetric < 110 gross
    first.volumetric_divisor = D("1000")  # as saved by an older version (sea W/M)
    db.commit()
    assert logged_in.post(f"/shipments/{s.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    assert db.get(Shipment, s.id).legs[0].volumetric_divisor == 1000  # an unchanged method keeps its divisor


def test_pickup_fee_and_address_only_when_pickup_is_required(logged_in, db):
    order, sku, _ = big_order(db)
    order.supplier.address, order.supplier.city, order.supplier.country = "No. 4 Shafu Road", "Shenzhen", "China"
    db.commit()
    page = logged_in.get(f"/shipments/new?order_id={order.id}").text
    assert "No. 4 Shafu Road" in re.search(r'data-default="([^"]*)"', page).group(1)
    data = refined_form(order, sku, pickup_required="yes", origin_address="Shafu Road, Shenzhen", pickup_fee_value="")
    response = logged_in.post("/shipments/new", data=data)
    assert response.status_code == 400 and "Enter the pickup fee" in response.text
    data["pickup_fee_value"] = "40"
    s = db.get(Shipment, save(logged_in, data))
    assert s.pickup_required and s.origin_address == "Shafu Road, Shenzhen" and freight.summary(s)["pickup"] == 40
    # Switched to No: both cleared, and the fee is out of the totals.
    data.update({"leg-0-id": str(s.legs[0].id), "pickup_required": "no", "pickup_fee_value": "40"})
    assert logged_in.post(f"/shipments/{s.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    s = db.get(Shipment, s.id)
    assert s.origin_address is None and s.pickup_fee_value == 0 and s.pickup_fee == 0
    summary = freight.summary(s)
    assert summary["pickup"] == 0 and summary["total"] == summary["freight"] + summary["platform"]


def test_scripts_are_versioned_by_their_content(logged_in, db):
    order, _, _ = big_order(db)
    page = logged_in.get(f"/shipments/new?order_id={order.id}").text
    digest = hashlib.sha256(Path("app/static/freight.js").read_bytes()).hexdigest()[:10]
    assert f'src="/static/freight.js?v={digest}"' in page
    assert re.search(r'src="/static/(menus|picker|forms)\.js"', page) is None  # never unversioned
    assert logged_in.get(f"/static/freight.js?v={digest}").status_code == 200


def test_a_forwarders_own_divisor_wins(logged_in, db):
    order, sku, _ = big_order(db)
    from .test_shipments import add_forwarder

    forwarder = db.scalar(select(Supplier).where(Supplier.type == "forwarder")) or add_forwarder(db)
    page = logged_in.get(f"/suppliers/{forwarder.id}/edit").text
    assert 'name="divisor_sea"' in page and 'placeholder="6000"' in page
    form = {"type": "forwarder", "name": forwarder.name, "divisor_sea": "5000", "divisor_air": ""}
    assert logged_in.post(f"/suppliers/{forwarder.id}/edit", data=form, follow_redirects=False).status_code == 303
    db.expire_all()
    assert db.get(Supplier, forwarder.id).divisor_overrides == {"sea": 5000}
    assert freight.divisor_for("sea", db.get(Supplier, forwarder.id)) == 5000 and freight.divisor_for("sea") == 6000
    bad = logged_in.post(f"/suppliers/{forwarder.id}/edit", data={**form, "divisor_sea": "12"})
    assert bad.status_code == 400 and "divisor" in bad.text
    data = refined_form(order, sku, transport_mode="sea", forwarder_id=str(forwarder.id))
    s = db.get(Shipment, save(logged_in, data))
    assert s.legs[0].volumetric_divisor == 5000
    assert '"sea": 5000' in logged_in.get(f"/shipments/new?order_id={order.id}").text
