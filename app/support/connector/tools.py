"""What the Claude connector can do with Carrier claims: list, read, add, add an update, edit.
There is no delete. Every change goes through app/support/claims.py (the same checks as the
form, the privacy guard included) and is kept in the claim's history as "Claude connector".
"""
from datetime import date
from decimal import Decimal
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User
from app.services import dates
from app.services.sales import local_today
from app.support import channels, claims
from app.support.models import CARRIERS, CLOSED, PLATFORMS, REASONS, STATUSES, CarrierClaim

CONNECTOR_NAME = "Claude connector"
# Not a real address: the connector's own user never logs in and is never emailed (disabled,
# no password, mail blocked). It is only who the claim's history says made a change.
CONNECTOR_EMAIL = "claude-connector@homiely.invalid"
EDITABLE = ("carrier", "carrier_name", "tracking_number", "platform", "order_id", "order_url", "sku", "reason",
            "claim_reference", "item_value", "amount_claimed", "amount_paid", "shipped_on", "submitted_on",
            "follow_up_on", "resolved_on", "notes")
MAX_LIST = 200


class ToolProblem(ValueError):
    """Shown to Claude as the tool's error."""


def connector_user(db: Session) -> User:
    user = db.scalar(select(User).where(User.email == CONNECTOR_EMAIL))
    if user is None:
        user = User(name=CONNECTOR_NAME, email=CONNECTOR_EMAIL, password_hash=None, role="read_only",
                    is_active=False, mail_blocked=True)
        db.add(user)
        db.flush()
    return user


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


def summary(claim: CarrierClaim, today: date) -> dict:
    return {"id": claim.id, "carrier": claim.carrier, "carrier_name": claim.carrier_name,
            "tracking_number": claim.tracking_number, "platform": claim.platform, "order_id": claim.order_id,
            "sku": claim.sku, "reason": claim.reason, "status": claim.status, "status_label": STATUSES[claim.status],
            "claim_reference": claim.claim_reference, "amount_claimed": _money(claim.amount_claimed),
            "amount_paid": _money(claim.amount_paid), "submitted_on": _day(claim.submitted_on),
            "follow_up_on": _day(claim.follow_up_on),
            "follow_up_due": bool(claim.open and claim.follow_up_on and claim.follow_up_on <= today)}


def detail(claim: CarrierClaim, today: date) -> dict:
    out = summary(claim, today)
    out.update({"order_url": channels.order_url(claim.platform, claim.order_id, claim.order_url),
                "tracking_url": channels.tracking_url(claim.carrier, claim.tracking_number),
                "item_value": _money(claim.item_value), "shipped_on": _day(claim.shipped_on),
                "resolved_on": _day(claim.resolved_on), "notes": claim.notes,
                "carrier_due_on": _day(claim.carrier_due_on), "carrier_update": claim.carrier_update,
                "history": [{"at": e.at.isoformat() if e.at else None,
                             "by": (e.user.name or "a user") if e.user else "the app",
                             "from_status": e.from_status, "to_status": e.to_status, "note": e.note}
                            for e in claim.events]})
    return out


def _claim(db: Session, claim_id: int) -> CarrierClaim:
    claim = db.get(CarrierClaim, claim_id)
    if claim is None:
        raise ToolProblem(f"There is no claim {claim_id}.")
    return claim


def _form(values: dict) -> dict:
    """The tool's values as the claim form's strings (money with 2 decimals, dates as typed)."""
    out = {}
    for name, value in values.items():
        if value is None:
            continue
        if isinstance(value, float):
            value = f"{value:.2f}"
        out[name] = str(value)
    return out


def list_claims(db: Session, carrier: str | None = None, status: str | None = None, view: str = "open",
                search: str = "", limit: int = 50) -> dict:
    if carrier is not None and carrier not in CARRIERS:
        raise ToolProblem(f"carrier must be one of {', '.join(CARRIERS)}.")
    if status is not None and status not in STATUSES:
        raise ToolProblem(f"status must be one of {', '.join(STATUSES)}.")
    if view not in claims.VIEWS:
        raise ToolProblem(f"view must be one of {', '.join(claims.VIEWS)}.")
    limit = max(1, min(int(limit), MAX_LIST))
    today = local_today()
    found = [r.claim for c in ([carrier] if carrier else CARRIERS) for r in claims.rows(db, c, view, today, search)]
    if status:
        found = [c for c in found if c.status == status]
    return {"count": len(found), "shown": min(len(found), limit), "claims": [summary(c, today) for c in found[:limit]]}


def get_claim(db: Session, claim_id: int) -> dict:
    return detail(_claim(db, claim_id), local_today())


def _same_parcel(db: Session, carrier: str, tracking_number: str) -> CarrierClaim | None:
    tracking = re.sub(r"\s+", "", tracking_number or "").upper()
    return db.scalar(select(CarrierClaim).where(CarrierClaim.carrier == carrier, CarrierClaim.tracking_number == tracking)
                     .order_by(CarrierClaim.id))


def create_claim(db: Session, values: dict) -> dict:
    """A new claim, unless this carrier already has one for the tracking number: then that one."""
    if values.get("carrier") in CARRIERS and (existing := _same_parcel(db, values["carrier"], values.get("tracking_number"))):
        return {"created": False, "duplicate": True,
                "message": f"Claim {existing.id} already exists for this parcel with this carrier; nothing was added.",
                "claim": detail(existing, local_today())}
    try:
        claim = claims.create(db, _form(values), connector_user(db))
    except claims.ClaimError as exc:
        raise ToolProblem(str(exc)) from exc
    db.flush()
    db.refresh(claim)
    return {"created": True, "duplicate": False, "claim": detail(claim, local_today())}


def add_claim_update(db: Session, claim_id: int, status: str | None = None, note: str | None = None,
                     on: str | None = None) -> dict:
    """A status change and/or a note in the claim's history; `on` (a date) goes in front of the note."""
    claim = _claim(db, claim_id)
    note = (note or "").strip()
    if on:
        try:
            day = dates.parse(on, "date of the update")
        except ValueError as exc:
            raise ToolProblem(str(exc)) from exc
        if not note:
            raise ToolProblem("A date goes with a note: please add the note too.")
        note = f"On {dates.fmt(day)}: {note}"
    try:
        claims.change_status(db, claim, status or claim.status, note, connector_user(db))
    except claims.ClaimError as exc:
        raise ToolProblem(str(exc)) from exc
    db.flush()
    db.refresh(claim)
    return {"updated": True, "claim": detail(claim, local_today())}


def edit_claim(db: Session, claim_id: int, changes: dict) -> dict:
    """Change some of a claim's details; the others stay. Status changes go through add_claim_update."""
    claim = _claim(db, claim_id)
    changes = {k: v for k, v in changes.items() if v is not None}
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise ToolProblem(f"These can't be edited here: {', '.join(sorted(unknown))}.")
    if not changes:
        raise ToolProblem("Nothing to change.")
    carrier, tracking = changes.get("carrier", claim.carrier), changes.get("tracking_number", claim.tracking_number)
    if (other := _same_parcel(db, carrier, tracking)) and other.id != claim.id:
        raise ToolProblem(f"Claim {other.id} already exists for this parcel with this carrier.")
    form = claims.form_values(claim) | _form(changes)
    try:
        claims.update(db, claim, form, connector_user(db),
                      note="Details edited: " + ", ".join(n.replace("_", " ") for n in EDITABLE if n in changes))
    except claims.ClaimError as exc:
        raise ToolProblem(str(exc)) from exc
    db.flush()
    db.refresh(claim)
    return {"updated": True, "claim": detail(claim, local_today())}


ENUMS = {"carriers": CARRIERS, "platforms": PLATFORMS, "reasons": REASONS, "statuses": STATUSES, "closed": CLOSED}
