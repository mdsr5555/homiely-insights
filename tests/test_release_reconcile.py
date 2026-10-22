"""scripts/release_reconcile.py: a snapshot of every order and shipment (no personal data), and a
compare that says what matches, what changed (totals: exit 1; other values: exit 3), the shipments
without a packing list, and the landed costs with what's missing."""
import json
from decimal import Decimal as D

from sqlalchemy import text

from app.models import Shipment, ShipmentLeg
from scripts import release_reconcile as rr

from .test_shipments import STORE_ADDRESS, big_order, create, fresh


def two_shipments(logged_in, db):
    order, orange, orange_fr = big_order(db)
    simple = create(logged_in, order, {orange: 60}, cartons=[(3, 60, 40, 40, 12)])
    leg = fresh(db, Shipment, simple).legs[0]
    leg.rate_per_kg = D("1.06")
    order.notes = "Call Jane on 07700 900123"
    db.commit()
    return order, fresh(db, Shipment, simple)


def test_a_snapshot_has_every_order_and_shipment_and_no_personal_data(logged_in, db):
    order, shipment = two_shipments(logged_in, db)
    data = rr.snapshot(db)
    text_ = json.dumps(data)
    assert set(data) == {"meta", "orders", "shipments", "counts", "amazon_links"}
    o = data["orders"][order.po_number]
    assert o["totals"]["total_units"] == 140 and o["shipments"] == [shipment.shipment_number]
    assert {l["sku"] for l in o["lines"].values()} == {line.sku.seller_sku for line in order.lines}
    s = data["shipments"][shipment.shipment_number]
    [leg] = s["legs"].values()
    assert leg["units_by_sku"] == {order.lines[0].sku.seller_sku: 60} and leg["totals"]["cartons"] == 3
    assert leg["totals"]["gross_kg"] == "36.00" and leg["totals"]["chargeable_kg"] is not None and s["totals"]["freight"] is not None
    assert data["counts"]["orders"] == 1 and data["counts"]["users"] == 1
    # Free text and addresses only as fingerprints: nothing personal is copied out.
    assert "07700" not in text_ and "Jane" not in text_ and "@" not in text_
    assert "1 High Street" in STORE_ADDRESS and "High Street" not in text_ and o["fields"]["notes"].startswith("sha256:")


def test_compare_matches_when_nothing_changed(logged_in, db):
    two_shipments(logged_in, db)
    before = json.loads(json.dumps(rr.snapshot(db)))
    code, lines = rr.compare(db, before)
    report = "\n".join(lines)
    assert code == 0 and "RESULT: MATCH" in report and "Orders with every total unchanged: 1 of 1" in report
    assert "LANDED COSTS" in report


def test_a_total_that_differs_stops_with_before_and_after(logged_in, db):
    order, shipment = two_shipments(logged_in, db)
    db.execute(text("UPDATE purchase_order_lines SET unit_price = 2.8333 WHERE id = :id"), {"id": order.lines[1].id})
    db.commit()
    db.expire_all()
    before = json.loads(json.dumps(rr.snapshot(db)))
    db.execute(text("UPDATE purchase_order_lines SET unit_price = 2.83 WHERE id = :id"), {"id": order.lines[1].id})  # as 0047 does
    db.execute(text("UPDATE shipment_carton_groups SET weight_kg = 13 WHERE leg_id = :id"), {"id": shipment.legs[0].id})
    db.commit()
    db.expire_all()
    code, lines = rr.compare(db, before)
    report = "\n".join(lines)
    assert code == 1 and "RESULT: DIFFERENCES - STOP" in report
    assert f"DIFF  Order {order.po_number}: goods_total 313.33 -> 313.20  (unit price had more than 2 decimals" in report
    assert f"DIFF  Shipment {shipment.shipment_number}: gross_kg 36.00 -> 39.00" in report


def test_other_values_that_changed_are_listed_and_missing_records_stop(logged_in, db):
    order, shipment = two_shipments(logged_in, db)
    before = json.loads(json.dumps(rr.snapshot(db)))
    db.execute(text("UPDATE shipment_legs SET fba_shipment_id = 'FBA0NEW' WHERE id = :id"), {"id": shipment.legs[0].id})
    db.commit()
    db.expire_all()
    code, lines = rr.compare(db, before)
    assert code == 3 and any("fba_shipment_id" in l and "FBA0NEW" in l for l in lines)
    # Amazon's inbound check filling in its status isn't a migration change: a note.
    db.execute(text("UPDATE shipment_legs SET fba_shipment_id = :old, amazon_status = 'RECEIVING' WHERE id = :id"),
               {"id": shipment.legs[0].id, "old": before["shipments"][shipment.shipment_number]["legs"][str(shipment.legs[0].id)]["fields"]["fba_shipment_id"]})
    db.commit()
    db.expire_all()
    code, lines = rr.compare(db, before)
    assert code == 0 and any("amazon_status updated by Amazon's inbound check" in l for l in lines)
    before["shipments"]["SH-2099-001"] = before["shipments"][shipment.shipment_number]
    code, lines = rr.compare(db, before)
    assert code == 1 and "DIFF  Shipment SH-2099-001: MISSING after the upgrade" in "\n".join(lines)


def test_shipments_without_a_packing_list_and_incomplete_landed_costs_are_listed(logged_in, db):
    order, shipment = two_shipments(logged_in, db)
    for leg in shipment.legs:
        leg.contents.clear()
    shipment.carton_types.clear()
    db.flush()
    other = db.get(ShipmentLeg, shipment.legs[0].id)
    other.rate_per_kg = None
    db.commit()
    assert any(shipment.shipment_number in line for line in rr.flagged_shipments(db))
    lines = rr.landed(db)
    assert lines[0].startswith("Landed costs: 1 (SKU per destination per shipment), 0 complete, 1 incomplete")
    assert any("INCOMPLETE, missing" in line and "rate/kg" in line for line in lines)
    assert lines[-1].startswith("To fill in: ")


def test_landed_costs_of_ddp_orders_have_no_shipment(db):
    """A DDP order's landed costs come from its delivery destinations (no shipment): listed as
    "DDP PO-..." (v0.7.0's rehearsal stopped here)."""
    from .test_ddp_agreement import ddp_baskets
    order = ddp_baskets(db)
    lines = rr.landed(db)
    assert any(line.startswith(f"  DDP {order.po_number} ({order.po_number}) -> ") for line in lines), lines


def test_the_checklist_names_real_orders_and_shipments_with_their_figures(logged_in, db):
    order, shipment = two_shipments(logged_in, db)
    before = json.loads(json.dumps(rr.snapshot(db)))
    lines = rr.checklist(db, before)
    report = "\n".join(lines)
    assert f"{order.po_number} (ready_for_shipment): 140 units" in report and f"/orders/{order.id}" in report
    assert f"{shipment.shipment_number} (has a packing list" in report and "36.00 kg" in report and f"/shipments/{shipment.id}" in report
    assert "PRODUCT COST" in report


def test_the_command_line(logged_in, db, tmp_path, capsys):
    two_shipments(logged_in, db)
    assert rr.main([]) == 2
    assert rr.main(["snapshot"]) == 0
    out = capsys.readouterr().out
    path = tmp_path / "before.json"
    path.write_text(out, encoding="utf-8")
    assert rr.main(["compare", str(path)]) == 0
    assert "RESULT: MATCH" in capsys.readouterr().out
