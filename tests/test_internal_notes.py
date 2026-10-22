"""Internal notes on orders and shipments: private reminders, editable at any status, with who
and when, every change in the activity log, and never in agreements, Asana, emails or exports."""
import re
from pathlib import Path

from sqlalchemy import select

from app.models import Activity, CompanyProfile, PurchaseOrder, Shipment
from app.services import agreement, asana, freight_agreement

from .conftest import log_in, make_user, new_client
from .test_freight_agreement import complete_shipment

SECRET = "Supplier owes us 20 units from the last order: chase Jet before paying the balance"


def everything_in(doc) -> str:
    """Every word of an agreement (titles, text, pairs, tables, bullets)."""
    parts = []
    for section in doc.sections:
        parts += [section.title or "", str(getattr(section, "intro", "") or "")]
        for block in section.blocks:
            parts += [block.title or "", getattr(block, "subheading", "") or "", str(getattr(block, "text", "") or "")]
            parts += [f"{k} {v}" for k, v in (block.pairs or [])]
            parts += list(getattr(block, "bullets", None) or [])
            table = getattr(block, "table", None)
            if table:
                parts += [" ".join(map(str, row)) for row in table.rows]
    return "\n".join(parts)


def test_notes_on_a_completed_order_and_a_shipment_with_who_and_when(logged_in, db):
    shipment = complete_shipment(logged_in, db)
    order = shipment.order
    order.status = "completed"
    db.commit()
    response = logged_in.post(f"/orders/{order.id}/internal-notes", data={"internal_notes": SECRET}, follow_redirects=False)
    assert response.status_code == 303
    response = logged_in.post(f"/shipments/{shipment.id}/internal-notes", data={"internal_notes": "Ask Tranbay for the POD"}, follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    order, shipment = db.get(PurchaseOrder, order.id), db.get(Shipment, shipment.id)
    assert order.internal_notes == SECRET and order.internal_notes_by == "Olivia Owner" and order.internal_notes_at
    assert shipment.internal_notes == "Ask Tranbay for the POD"
    page = logged_in.get(f"/orders/{order.id}").text
    assert "Internal notes" in page and SECRET in page and "Saved by Olivia Owner" in page
    box = page.split("data-internal-notes")[0].rsplit("<section", 1)[1]
    assert "bg-white" in box and "amber" not in box  # white like the other panels
    assert "Ask Tranbay for the POD" in logged_in.get(f"/shipments/{shipment.id}").text
    # Every change logged; clearing too.
    logged_in.post(f"/orders/{order.id}/internal-notes", data={"internal_notes": ""})
    log = [a.message for a in db.scalars(select(Activity).where(Activity.kind == "internal_notes").order_by(Activity.id))]
    assert log[0].startswith(f"Internal notes on {order.po_number} added: Supplier owes us")
    assert log[1] == f"Internal notes on {shipment.shipment_number} added: Ask Tranbay for the POD"
    assert log[2] == f"Internal notes on {order.po_number} cleared"


def test_read_only_users_cant_change_them(logged_in, db):
    shipment = complete_shipment(logged_in, db)
    make_user(db, "viewer@example.com", role="read_only")
    viewer = log_in(new_client(), "viewer@example.com")
    assert viewer.post(f"/orders/{shipment.order.id}/internal-notes", data={"internal_notes": "x"}, follow_redirects=False).status_code == 403
    assert 'action="/orders/' + str(shipment.order.id) + '/internal-notes"' not in viewer.get(f"/orders/{shipment.order.id}").text


def test_never_in_agreements_or_asana(logged_in, db):
    shipment = complete_shipment(logged_in, db)
    order = shipment.order
    logged_in.post(f"/orders/{order.id}/internal-notes", data={"internal_notes": SECRET})
    logged_in.post(f"/shipments/{shipment.id}/internal-notes", data={"internal_notes": SECRET})
    db.expire_all()
    order, shipment = db.get(PurchaseOrder, order.id), db.get(Shipment, shipment.id)
    profile = db.get(CompanyProfile, 1)
    texts = [everything_in(freight_agreement.build(shipment, profile)),
             asana.task_notes(order, "https://inventory.example.com/orders/1"), asana.full_notes(order),
             asana.shipment_comment(shipment, "Olivia", created=True), asana.submitted_comment(order, "Olivia"),
             asana.ready_comment(order, "Olivia"), asana.completed_comment(order, "Olivia")]
    order.incoterm, order.deposit_type, order.deposit_value, order.status = "EXW", "percent", 30, "in_production"
    try:
        texts.append(everything_in(agreement.build(order, profile, agreement.current_terms(db))))
    except agreement.AgreementError:
        pass  # this order isn't complete enough for one: nothing could show
    for text in texts:
        assert "Supplier owes us" not in text


def test_only_the_notes_own_code_reads_them():
    """A guard for later: agreements, Asana, emails and exports must never read internal notes."""
    root = Path(__file__).parents[1]
    allowed = {"app/models.py", "app/services/internal_notes.py", "app/routes/orders.py", "app/routes/shipments.py",
               "app/templates/_internal_notes.html", "app/templates/order.html", "app/templates/shipment.html"}
    found = set()
    for path in list((root / "app").rglob("*.py")) + list((root / "app").rglob("*.html")):
        relative = path.relative_to(root).as_posix()
        if re.search(r"internal_notes", path.read_text(encoding="utf-8")):
            found.add(relative)
    assert found <= allowed, found - allowed
