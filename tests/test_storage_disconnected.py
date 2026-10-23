"""Storage disconnected (STORAGE_AUTOMATION=false, the default, until Storage is redesigned):
receiving a shipment leg (Private UK included), a DDP delivery, completing an order and reversing
a receipt don't change Storage; old automatic entries are kept but excluded (migration 0069), so
Stock cards' Storage is only what was entered by hand (0 if none)."""
import importlib.util
from datetime import timedelta
from html import unescape
from pathlib import Path

from sqlalchemy import select, text

from app.config import get_settings
from app.models import PurchaseOrder, StorageMovement
from app.services.sales import local_today
from app.services.shipments import storage_units, transit_units

from .test_shipments import FBA_ID, big_order, create, fresh, legs_of, receive
from .test_super_admin_ddp import ddp_order, receive_delivery
from .test_web import tick


def movements(db):
    db.expire_all()
    return db.scalars(select(StorageMovement)).all()


def test_storage_automation_is_off_by_default():
    assert get_settings().storage_automation is False


def test_receipts_completions_and_reversals_leave_storage_alone(logged_in, db):
    order, orange, orange_fr = big_order(db)
    tick(db, orange)
    create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    page = unescape(receive(logged_in, db, private, [40]).text)
    assert "added to storage" not in page
    assert legs_of(db, private)[0].status == "received" and transit_units(db, [orange.id]) == {orange.id: 0}
    logged_in.post(f"/orders/{order.id}/complete")
    assert fresh(db, PurchaseOrder, order.id).status == "completed"
    assert movements(db) == [] and storage_units(db, [orange.id]) == {orange.id: 0}
    assert "(Storage isn't changed)" in unescape(logged_in.get(f"/shipments/{private}").text)  # moving back says so
    # Back from Received (super admin): in Transit again, Storage untouched.
    assert logged_in.post(f"/shipments/{private}/status", data={"status": "in_transit"}).status_code == 200
    assert transit_units(db, [orange.id]) == {orange.id: 40}
    assert movements(db) == [] and storage_units(db, [orange.id]) == {orange.id: 0}


def test_a_ddp_delivery_to_private_uk_leaves_storage_alone(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    today = local_today()
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": today.isoformat(),
                                                     "ddp_eta": (today + timedelta(days=45)).isoformat()})
    uk, private = fresh(db, PurchaseOrder, order.id).ddp_destinations
    page = unescape(receive_delivery(logged_in, order, private, [38, 10]).text)
    assert "Private UK received." in page and "added to storage" not in page
    assert movements(db) == [] and storage_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}


def test_old_automatic_entries_are_excluded_and_hand_entries_still_count(logged_in, db):
    order, orange, orange_fr = big_order(db)
    tick(db, orange)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    db.add_all([
        StorageMovement(sku_id=orange.id, type="received", quantity=40, shipment_id=private, note="Received from SH-1 (Private UK)"),
        StorageMovement(sku_id=orange.id, type="adjust", quantity=-5, note="Reversed: order PO-1 deleted"),
        StorageMovement(sku_id=orange.id, type="received", quantity=7, order_id=order.id, note="Received from PO-1 (DDP, Private UK)"),
        StorageMovement(sku_id=orange.id, type="count", quantity=12, note="Counted in the unit"),  # by hand
        StorageMovement(sku_id=orange.id, type="adjust", quantity=3, note="Found a box"),  # by hand
    ])
    db.commit()
    # Migration 0069's rule marks the automatic ones excluded (kept in the table).
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0069_storage_excluded.py"
    spec = importlib.util.spec_from_file_location("m0069", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    listed = db.execute(text(migration.LISTED)).all()  # what it prints: the master SKU when there is one
    assert len(listed) == 3 and {row[2] for row in listed} == {orange.display_sku}
    db.execute(text(f"UPDATE storage_movements SET excluded = true WHERE {migration.AUTOMATIC}"))
    db.commit()
    kept = {m.note: m.excluded for m in movements(db)}
    assert kept == {"Received from SH-1 (Private UK)": True, "Reversed: order PO-1 deleted": True,
                    "Received from PO-1 (DDP, Private UK)": True, "Counted in the unit": False, "Found a box": False}
    assert storage_units(db, [orange.id]) == {orange.id: 15}  # 12 counted + 3, nothing automatic
