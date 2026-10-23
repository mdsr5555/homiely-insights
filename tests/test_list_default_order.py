"""The Orders and Shipments lists: by status (Cancelled last), newest first in each status."""
from app.models import Shipment

from .test_orders import add_supplier, make_order
from .test_web import seed


def _positions(page: str, names: list[str]) -> list[str]:
    return sorted(names, key=page.index)


def test_orders_list_goes_by_status_then_newest_first(logged_in, db):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    statuses = ["cancelled", "completed", "finding_supplier", "ready_for_shipment", "in_production",
                "finding_supplier", "completed", "cancelled"]
    po = {}
    for i, status in enumerate(statuses):
        po.setdefault(status, []).append(make_order(db, supplier, orange, 5, status=status, seq=i + 1).po_number)
    page = logged_in.get("/orders").text
    expected = [*reversed(po["finding_supplier"]), *po["in_production"], *po["ready_for_shipment"],
                *reversed(po["completed"]), *reversed(po["cancelled"])]
    assert _positions(page, expected) == expected
    # One status chosen: newest first.
    page = logged_in.get("/orders?status=completed").text
    assert _positions(page, po["completed"]) == list(reversed(po["completed"]))


def test_shipments_list_goes_by_status_then_newest_first(logged_in, db):
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 50, status="ready_for_shipment")
    statuses = ["received", "cancelled", "booked", "delivered", "in_transit", "booked", "received", "cancelled"]
    numbers = {}
    for i, status in enumerate(statuses, start=1):
        number = f"SH-2026-{i:03d}"
        db.add(Shipment(shipment_number=number, year=2026, seq=i, order_id=order.id, status=status))
        numbers.setdefault(status, []).append(number)
    db.commit()
    page = logged_in.get("/shipments").text
    expected = [*reversed(numbers["booked"]), *numbers["in_transit"], *numbers["delivered"],
                *reversed(numbers["received"]), *reversed(numbers["cancelled"])]
    assert _positions(page, expected) == expected
    page = logged_in.get("/shipments?status=received").text
    assert _positions(page, numbers["received"]) == list(reversed(numbers["received"]))
