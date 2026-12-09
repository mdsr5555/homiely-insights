"""Carrier claims: one row per parcel claimed with Evri, Royal Mail, Yodel or another carrier,
with its tracking number, the order it belongs to (on any platform), the money and each change.

Only references are kept: no buyer's name, address or message (the form says so too).
"""
import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import User
from app.services import dates
from app.services.orders import money_value
from app.services.sales import local_today
from app.support import channels
from app.support.models import CARRIERS, CLOSED, PLATFORMS, REASONS, STATUSES, CarrierClaim, CarrierClaimEvent

TRACKING_NUMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 -]{2,59}$")
FIELDS = ("carrier", "carrier_name", "tracking_number", "platform", "order_id", "order_url", "sku", "reason", "status",
          "claim_reference", "item_value", "amount_claimed", "amount_paid", "shipped_on", "submitted_on", "follow_up_on",
          "resolved_on", "notes")
VIEWS = {"open": "Open", "follow_up": "Follow up due", "closed": "Paid or rejected", "all": "All"}


class ClaimError(ValueError):
    """A problem with what was entered; the message is shown to the user."""


# Claims keep references only. Free text (notes, the carrier's name, a status note) is refused when
# it holds what looks like an email address, a UK phone number or a UK postcode, from the form and
# from the Claude connector alike.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
UK_PHONE = re.compile(r"(?<![\w-])(?:\+44\s?(?:\(0\)\s?)?|0)\d(?:[\s-]?\d){8,9}(?![\w-])")
UK_POSTCODE = re.compile(r"\b(?:GIR\s?0AA|[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2})\b")  # capitals only: "x2 3ft" isn't one
PRIVATE = (("an email address", EMAIL), ("a phone number", UK_PHONE), ("a postcode", UK_POSTCODE))


def private_detail(text: str | None) -> str | None:
    """What personal detail `text` seems to hold ("an email address"...), or None."""
    for what, pattern in PRIVATE:
        if text and pattern.search(text):
            return what
    return None


def check_private(text: str | None, label: str) -> None:
    if what := private_detail(text):
        raise ClaimError(f"The {label} seems to hold {what}. Carrier claims keep references only: "
                         "please leave out buyers' names, addresses, emails and phone numbers.")


def _text(form: dict, name: str, limit: int) -> str | None:
    value = (form.get(name) or "").strip()
    if len(value) > limit:
        raise ClaimError(f"The {name.replace('_', ' ')} is too long (at most {limit} characters).")
    return value or None


def _choice(form: dict, name: str, choices: dict, default: str) -> str:
    value = (form.get(name) or default).strip()
    if value not in choices:
        raise ClaimError(f"Please choose a {name.replace('_', ' ')} from the list.")
    return value


def apply(claim: CarrierClaim, form: dict) -> None:
    """Check the form and copy it onto `claim` (ClaimError when something's wrong)."""
    carrier = _choice(form, "carrier", CARRIERS, "")
    tracking = re.sub(r"\s+", "", form.get("tracking_number") or "").upper()
    if not tracking:
        raise ClaimError("Please enter the parcel's tracking number.")
    if not TRACKING_NUMBER.match(tracking):
        raise ClaimError("The tracking number can only have letters, digits and dashes.")
    carrier_name = _text(form, "carrier_name", 100)
    if carrier == "other" and not carrier_name:
        raise ClaimError("Please enter the carrier's name.")
    order_url = _text(form, "order_url", 500)
    if order_url and not order_url.lower().startswith("https://"):
        raise ClaimError("The order link must start with https://")
    try:
        values = dict(
            item_value=money_value(form.get("item_value"), "The item value"),
            amount_claimed=money_value(form.get("amount_claimed"), "The amount claimed"),
            amount_paid=money_value(form.get("amount_paid"), "The amount paid"),
            shipped_on=dates.parse(form.get("shipped_on"), "date sent"),
            submitted_on=dates.parse(form.get("submitted_on"), "date the claim was made"),
            follow_up_on=dates.parse(form.get("follow_up_on"), "follow-up date"),
            resolved_on=dates.parse(form.get("resolved_on"), "date it was settled"),
        )
    except ValueError as exc:
        raise ClaimError(str(exc)) from exc
    claim.carrier, claim.carrier_name = carrier, carrier_name if carrier == "other" else None
    claim.tracking_number = tracking
    claim.platform = _choice(form, "platform", PLATFORMS, "ebay")
    claim.order_id = _text(form, "order_id", 100)
    claim.order_url = order_url
    claim.sku = _text(form, "sku", 100)
    claim.reason = _choice(form, "reason", REASONS, "lost")
    claim.claim_reference = _text(form, "claim_reference", 100)
    claim.notes = _text(form, "notes", 4000)
    check_private(claim.notes, "notes")
    check_private(carrier_name, "carrier's name")
    for name, value in values.items():
        setattr(claim, name, value)


def create(db: Session, form: dict, user: User | None) -> CarrierClaim:
    claim = CarrierClaim(status=_choice(form, "status", STATUSES, "not_started"), created_by_id=user.id if user else None)
    apply(claim, form)
    _settle(claim, None, local_today())
    db.add(claim)
    db.flush()
    db.add(CarrierClaimEvent(claim_id=claim.id, user_id=user.id if user else None, to_status=claim.status, note="Claim added"))
    return claim


def update(db: Session, claim: CarrierClaim, form: dict, user: User | None, note: str = "Details edited") -> None:
    before = claim.status
    apply(claim, form)
    claim.status = _choice(form, "status", STATUSES, before)
    _settle(claim, before, local_today())
    db.add(CarrierClaimEvent(claim_id=claim.id, user_id=user.id if user else None,
                             from_status=before if claim.status != before else None,
                             to_status=claim.status if claim.status != before else None, note=note))


def change_status(db: Session, claim: CarrierClaim, status: str, note: str, user: User | None) -> None:
    """A status change and/or a note, kept in the claim's history."""
    status = _choice({"status": status}, "status", STATUSES, claim.status)
    note = (note or "").strip()
    if len(note) > 2000:
        raise ClaimError("The note is too long (at most 2000 characters).")
    if status == claim.status and not note:
        raise ClaimError("Choose a new status or write a note.")
    check_private(note, "note")
    before = claim.status
    claim.status = status
    _settle(claim, before, local_today())
    db.add(CarrierClaimEvent(claim_id=claim.id, user_id=user.id if user else None,
                             from_status=before if status != before else None,
                             to_status=status if status != before else None, note=note or None))


FIRST_FOLLOW_UP_DAYS = 14  # about 10 working days: when the carrier hasn't said when it will answer
CHASE_AGAIN_DAYS = 7


def _settle(claim: CarrierClaim, before: str | None, today: date) -> None:
    """Dates that follow from the status: made today when it's first submitted (and a follow-up
    in 14 days unless one is set), settled today when it's paid or rejected (unless typed), and no
    settled date while it's still open."""
    if claim.status != "not_started" and claim.submitted_on is None and before in (None, "not_started"):
        claim.submitted_on = today
    if claim.status != "not_started" and before in (None, "not_started") and claim.follow_up_on is None             and claim.status not in CLOSED:
        claim.follow_up_on = (claim.submitted_on or today) + timedelta(days=FIRST_FOLLOW_UP_DAYS)
    if claim.status in CLOSED:
        claim.resolved_on = claim.resolved_on or today
        claim.follow_up_on = None
    elif before in CLOSED:
        claim.resolved_on = None


# ---------------------------------------------------------------- the list


@dataclass
class Row:
    claim: CarrierClaim
    order_url: str | None
    tracking_url: str | None
    follow_up_due: bool


def rows(db: Session, carrier: str, view: str, today: date, search: str = "") -> list[Row]:
    stmt = select(CarrierClaim).options(selectinload(CarrierClaim.events)).where(CarrierClaim.carrier == carrier)
    if view == "open":
        stmt = stmt.where(CarrierClaim.status.not_in(CLOSED))
    elif view == "closed":
        stmt = stmt.where(CarrierClaim.status.in_(CLOSED))
    elif view == "follow_up":
        stmt = stmt.where(CarrierClaim.status.not_in(CLOSED), CarrierClaim.follow_up_on <= today)
    if search := search.strip():
        like = f"%{search.upper()}%"
        stmt = stmt.where(func.upper(CarrierClaim.tracking_number).like(like) | func.upper(CarrierClaim.order_id).like(like)
                          | func.upper(CarrierClaim.claim_reference).like(like) | func.upper(CarrierClaim.sku).like(like))
    stmt = stmt.order_by(CarrierClaim.follow_up_on.is_(None), CarrierClaim.follow_up_on, CarrierClaim.id.desc())
    return [row(c, today) for c in db.scalars(stmt)]


def row(claim: CarrierClaim, today: date) -> Row:
    return Row(claim, channels.order_url(claim.platform, claim.order_id, claim.order_url),
               channels.tracking_url(claim.carrier, claim.tracking_number),
               bool(claim.open and claim.follow_up_on and claim.follow_up_on <= today))


def counts(db: Session, today: date) -> dict[str, dict[str, int]]:
    """Per carrier: open claims and those whose follow-up date has come."""
    result = {c: {"open": 0, "follow_up": 0} for c in CARRIERS}
    for carrier, status, follow_up in db.execute(
            select(CarrierClaim.carrier, CarrierClaim.status, CarrierClaim.follow_up_on).where(CarrierClaim.status.not_in(CLOSED))):
        result[carrier]["open"] += 1
        if follow_up and follow_up <= today:
            result[carrier]["follow_up"] += 1
    return result


def form_values(claim: CarrierClaim | None) -> dict:
    """The form's fields for an existing claim (dates as DD/MM/YYYY, money with 2 decimals)."""
    if claim is None:
        return {}
    out = {}
    for name in FIELDS:
        value = getattr(claim, name)
        if isinstance(value, date):
            value = dates.fmt(value)
        elif name in ("item_value", "amount_claimed", "amount_paid"):
            value = "" if value is None else f"{value:.2f}"
        out[name] = value or ""
    return out


# ---------------------------------------------------------------- chasing the carrier


def follow_up_email(claim: CarrierClaim, today: date) -> tuple[str, str]:
    """A short email to chase the carrier, for a person to copy and send (subject, body)."""
    carrier = CARRIERS[claim.carrier] if claim.carrier != "other" else (claim.carrier_name or "the carrier")
    ref = claim.claim_reference
    subject = f"Claim {ref} – parcel {claim.tracking_number}" if ref else f"Claim for parcel {claim.tracking_number}"
    made = f" on {claim.submitted_on:%d/%m/%Y}" if claim.submitted_on else ""
    what = {"lost": "lost", "damaged": "damaged", "late": "delivered late", "wrong_address": "delivered to the wrong address"}
    lines = [f"Hello {carrier} claims team,", "",
             f"We made a claim{made}{f' (reference {ref})' if ref else ''} for parcel {claim.tracking_number}, "
             f"which was {what.get(claim.reason, 'not delivered as expected')}"
             + (f", claiming £{claim.amount_claimed:.2f}" if claim.amount_claimed is not None else "") + "."]
    if claim.carrier_due_on and claim.carrier_due_on < today:
        lines.append(f"You told us we would hear back by {claim.carrier_due_on:%d/%m/%Y}, but we haven't had an update yet.")
    else:
        lines.append("We haven't had an update yet.")
    lines += ["Please could you let us know where the claim stands and when we can expect a decision?", "",
              "Kind regards,", "Homiely"]
    return subject, "\n".join(lines)


def chased(db: Session, claim: CarrierClaim, user: User | None, today: date) -> None:
    """We've chased the carrier: noted, and the next follow-up in 7 days."""
    claim.follow_up_on = today + timedelta(days=CHASE_AGAIN_DAYS)
    db.add(CarrierClaimEvent(claim_id=claim.id, user_id=user.id if user else None,
                             note=f"Chased the carrier. Next follow-up {claim.follow_up_on:%d/%m/%Y}."))


def settle_suggestion(db: Session, claim: CarrierClaim, accept: bool, user: User | None) -> None:
    """A carrier's email said paid or rejected: a person confirms it (the claim settles) or ignores it."""
    if not claim.suggested_status:
        raise ClaimError("There's nothing to confirm on this claim.")
    if accept:
        before = claim.status
        claim.status = claim.suggested_status
        if claim.suggested_amount is not None and claim.status == "paid":
            claim.amount_paid = claim.suggested_amount
        _settle(claim, before, local_today())
        db.add(CarrierClaimEvent(claim_id=claim.id, user_id=user.id if user else None, from_status=before,
                                 to_status=claim.status, note="Confirmed from the carrier's email."))
    else:
        db.add(CarrierClaimEvent(claim_id=claim.id, user_id=user.id if user else None,
                                 note=f"Ignored the email's suggestion ({STATUSES[claim.suggested_status].lower()})."))
    claim.suggested_status = claim.suggested_amount = claim.suggested_note = None
