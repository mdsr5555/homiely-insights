"""Shipments: Save for later. The new shipment form saved as a Draft with incomplete fields
allowed; listed with a Draft badge, opened and edited again, deleted. A draft counts nowhere:
not Transit or stock, the order's shipped and remaining units, Asana, agreements or product
costs. Create shipment checks everything as before and removes the draft."""
from html import unescape

from sqlalchemy import func, select

from app.models import Activity, PurchaseOrder, Shipment, ShipmentDraft
from app.services import asana, landed_cost
from app.services.shipments import transit_units

from .conftest import log_in, make_user, new_client
from .test_shipments import big_order, shipment_form


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def save_draft(client, data):
    return client.post("/shipments/new", data={**data, "_action": "draft"}, follow_redirects=False)


def test_save_for_later_keeps_an_incomplete_shipment_that_counts_nowhere(as_manager, db, monkeypatch):
    sent = []
    monkeypatch.setattr(asana, "update", lambda order, comment: sent.append(comment))
    order, orange, orange_fr = big_order(db)
    activity_before = count(db, Activity)
    # The form offers it on a new shipment (not when editing one).
    form = as_manager.get(f"/shipments/new?order_id={order.id}").text
    assert 'name="_action" value="draft"' in form and "Save for later" in form and "formnovalidate" in form
    # Incomplete: no forwarder, no destinations, a dispatch date that isn't one yet.
    response = save_draft(as_manager, {"order_id": str(order.id), "vessel": "MSC Anna", "dispatch_date": "next wee"})
    assert response.status_code == 303 and response.headers["location"] == "/shipments"
    draft = db.scalar(select(ShipmentDraft))
    assert draft.order_id == order.id and draft.saved_by_name == "Mia Manager" and draft.fields["vessel"] == ["MSC Anna"]
    # Nothing else changed.
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert count(db, Shipment) == 0 and order.shipped_units == 0 and order.remaining_units == 140
    assert transit_units(db, [orange.id, orange_fr.id]) in ({}, {orange.id: 0, orange_fr.id: 0})
    assert sent == [] and count(db, Activity) == activity_before
    assert landed_cost.all_costs(db) == []  # no product costs from it
    # Listed with a Draft badge, before the shipments.
    page = unescape(as_manager.get("/shipments").text)
    row = page.split(f'data-draft="{draft.id}"')[1].split("</li>")[0]
    assert "data-draft-badge>Draft<" in row and order.po_number in row and "Mia Manager" in row
    assert f'href="/shipments/drafts/{draft.id}"' in row
    assert f'data-draft="{draft.id}"' in as_manager.get("/shipments", params={"status": "draft"}).text
    assert "data-drafts" not in as_manager.get("/shipments", params={"status": "booked"}).text
    # Opened again: the form as saved, still a draft.
    reopened = unescape(as_manager.get(f"/shipments/drafts/{draft.id}").text)
    assert 'name="vessel"' in reopened and 'value="MSC Anna"' in reopened
    assert f'name="draft_id" value="{draft.id}"' in reopened and "data-draft-note" in reopened
    # Saved again: the same draft, updated.
    response = save_draft(as_manager, {"order_id": str(order.id), "vessel": "MSC Bella", "draft_id": str(draft.id)})
    assert response.status_code == 303 and count(db, ShipmentDraft) == 1
    db.expire_all()
    assert db.get(ShipmentDraft, draft.id).fields["vessel"] == ["MSC Bella"]


def test_creating_a_draft_checks_everything_and_then_removes_it(as_manager, db, monkeypatch):
    sent = []
    monkeypatch.setattr(asana, "update", lambda order, comment: sent.append(comment))
    order, orange, _ = big_order(db)
    save_draft(as_manager, {"order_id": str(order.id), "vessel": "MSC Anna"})
    draft = db.scalar(select(ShipmentDraft))
    # Create shipment from the draft, still incomplete: the full checks, nothing saved, the draft kept.
    response = as_manager.post("/shipments/new", data={"order_id": str(order.id), "draft_id": str(draft.id), "vessel": "MSC Anna"})
    assert response.status_code == 400 and "Nothing was saved" in response.text
    assert f'name="draft_id" value="{draft.id}"' in response.text
    assert count(db, Shipment) == 0 and count(db, ShipmentDraft) == 1
    # Complete: created (Booked) and counted as usual; the draft is gone.
    response = as_manager.post("/shipments/new", data=shipment_form(order, {orange: 20}, draft_id=str(draft.id)), follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    db.expire_all()
    shipment = db.scalar(select(Shipment))
    assert shipment.status == "booked" and count(db, ShipmentDraft) == 0
    assert db.get(PurchaseOrder, order.id).shipped_units == 20 and sent  # Asana told now


def test_drafts_are_deleted_and_need_the_create_permission(as_manager, db):
    order, *_ = big_order(db)
    save_draft(as_manager, {"order_id": str(order.id)})
    draft = db.scalar(select(ShipmentDraft))
    make_user(db, "viewer@example.com", role="read_only", name="Rita Reader")
    viewer = log_in(new_client(), "viewer@example.com")
    assert viewer.get(f"/shipments/drafts/{draft.id}").status_code == 403
    assert save_draft(viewer, {"order_id": str(order.id)}).status_code == 403
    assert viewer.post(f"/shipments/drafts/{draft.id}/delete").status_code == 403
    assert "/shipments/drafts/" not in viewer.get("/shipments").text  # listed, but no Open or Delete
    assert as_manager.post(f"/shipments/drafts/{draft.id}/delete", follow_redirects=False).status_code == 303
    assert count(db, ShipmentDraft) == 0 and as_manager.get(f"/shipments/drafts/{draft.id}").status_code == 404
