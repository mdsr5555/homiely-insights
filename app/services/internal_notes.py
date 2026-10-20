"""Internal notes on orders and shipments: our own reminders, private. Editable at any status
(Completed and Cancelled too); the box shows who saved them last and when, and every change is
in the activity log. They're kept apart from the order's / shipment's own notes on purpose, so
they never reach agreements, Asana, emails or exports (none of those read these fields)."""
from datetime import UTC, datetime

from app.services.activity import log

MAX_LENGTH = 5000


class NotesError(ValueError):
    pass


def save(record, text: str, user, order, shipment=None) -> bool:
    """Save `record`'s (an order's or a shipment's) internal notes; True if they changed. Logged
    on `order`'s activity (and the shipment's, if given)."""
    text = (text or "").replace("\r\n", "\n").strip()
    if len(text) > MAX_LENGTH:
        raise NotesError(f"Internal notes: {MAX_LENGTH:,} characters at most (these are {len(text):,}).")
    before = record.internal_notes or ""
    if text == before:
        return False
    record.internal_notes = text or None
    record.internal_notes_by = (user.name or user.email) if user else None
    record.internal_notes_at = datetime.now(UTC)
    where = shipment.shipment_number if shipment else order.po_number
    if not text:
        message = f"Internal notes on {where} cleared"
    else:
        shown = text if len(text) <= 300 else text[:297] + "…"
        message = f"Internal notes on {where} {'added' if not before else 'updated'}: {shown}"
    log(order, "internal_notes", message, user, shipment=shipment)
    return True
