"""Support → eBay at Level 0: the queue of eBay cases to answer.

check() is the whole run (the worker's support_ebay job, on a schedule on production and from
the Check now button anywhere):
1. sync: every open item-not-received inquiry and escalated case the eBay returns sync stored
   (ebay_returns, references only) becomes a thread; closed ones leave the queue.
2. tracking: for threads without it, the order's shipping fulfilment (tracking number, carrier,
   shipped date) is read from eBay once. Never the address.
3. suggest: threads that are new or whose facts changed get one Claude call each (app/support/
   ai.py), within the monthly budget and at most MAX_CALLS_PER_RUN a run.
4. messages (step 3b): the seller's eBay messages and eBay's notices (app/support/ebay/messages.py),
   before the suggestions, so a buyer's new message gets one too.
5. tracking status: for each open inquiry and case, the parcel's status as eBay tracks it (e.g.
   DELIVERED), read again at every check; a conversation about the same order shows it too.
6. sends (app/support/sending.py): replies the owner allowed to go by themselves (Level 2, set in
   Settings) go out, only when every check there passes and SUPPORT_ALLOW_WRITES is on.
"""
import datetime as dt
import hashlib
import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ebay_models import EbayAccount, EbayListing, EbayReturn, EbayVariation
from app.support import ai
from app.support.channels import carrier_from_tracking
from app.models import User
from app.support.models import DECISIONS, OPEN_THREADS, SupportReview, SupportThread

log = logging.getLogger(__name__)

KINDS = ("inquiry", "case")  # the cases; "message" and "notice" threads are app/support/ebay/messages.py's
MAX_CALLS_PER_RUN = 15
# Bumped when the playbook changes how conversations are answered: each open conversation then
# gets one new suggestion (v2, 9 December 2026: a reply for every type, priorities).
MESSAGE_PLAYBOOK = "v4"  # v4 (9 December 2026): the parcel's tracking status from eBay
QUIET_DAYS = 7  # a conversation with nothing to do moves to Done after this many days without a message
MAX_TRACKING_LOOKUPS = 60
EVERY_MINUTES = 30  # on production (SUPPORT_EBAY_SCHEDULED): every 30 minutes from 07:00 to 21:00 (worker/main.py)


def schedule() -> str:
    """When the check runs in this copy, in words (Support → eBay and Connected accounts)."""
    from app.config import get_settings

    s = get_settings()
    if s.syncs_scheduled and s.support_ebay_scheduled:
        return f"Checks by itself every {EVERY_MINUTES} minutes from 07:00 to 21:00; Check now any time"
    if s.syncs_scheduled:
        return "Not on a schedule: SUPPORT_EBAY_SCHEDULED is off on this server, so only when you press Check now"
    return "Only when you press Check now (this copy isn't production, so nothing runs by itself)"
FULFILMENT_PATH = "/sell/fulfillment/v1/order/{order}/shipping_fulfillment"
# One inquiry or case, with the parcel's tracking as eBay follows it (Post-Order API, GET only).
DETAIL_PATHS = {"inquiry": "/post-order/v2/inquiry/{id}", "case": "/post-order/v2/casemanagement/{id}"}
HISTORY_KEYS = {"inquiry": "inquiryHistoryDetails", "case": "caseHistoryDetails"}
MAX_STATUS_LOOKUPS = 60
STATUS_EVERY = dt.timedelta(minutes=25)  # read again at each check (every 30 minutes on production)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def is_open(status: str | None) -> bool:
    return "CLOSED" not in (status or "").upper()


def buyer_turn(status: str | None) -> bool:
    """eBay is waiting for the buyer (e.g. WAITING_BUYER_RESPONSE): nothing for us to do, no call."""
    return "WAITING_BUYER" in (status or "").upper()


def facts_hash(thread: SupportThread) -> str:
    """What a suggestion depends on: a new one only when one of these changes."""
    if thread.source == "message":
        parts = ["message", thread.last_message_id, thread.sku, MESSAGE_PLAYBOOK]
        if thread.tracking_number:  # found since: a new suggestion that names the carrier
            parts += [thread.tracking_number, str(thread.shipped_on or "")]
        if thread.tracking_status:  # eBay's tracking moved on (e.g. now delivered)
            parts += ["tracking", thread.tracking_status]
        state = ai.order_state(thread)
        if state:  # refunded, cancelled…: the reply must follow
            parts += ["order", state]
        claim = thread.claim
        if claim is not None:  # a claim made or moved on: the reply says where it stands
            parts += ["claim", claim.status, str(claim.carrier_due_on or "")]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()
    parts = [thread.source, thread.ebay_status, thread.order_ref, thread.sku, thread.tracking_number, thread.carrier,
             str(thread.shipped_on or "")]
    if state := ai.order_state(thread):
        parts.append(state)
    if thread.tracking_status:
        parts += ["tracking", thread.tracking_status]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _item(db: Session, row: EbayReturn) -> tuple[str | None, str | None]:
    """The SKU and the listing's title."""
    if row.variation_id is not None:
        found = db.execute(select(EbayVariation.sku, EbayListing.title).join(EbayListing, EbayListing.id == EbayVariation.listing_id)
                           .where(EbayVariation.id == row.variation_id)).first()
        if found:
            return found[0] or None, found[1] or None
    if row.item_ref:
        found = db.execute(select(EbayListing.sku, EbayListing.title).where(EbayListing.item_id == row.item_ref).limit(1)).first()
        if found:
            return found[0] or None, found[1] or None
    return None, None


def sync(db: Session, account_id: int | None = None) -> dict:
    """Open eBay inquiries and cases → threads; returns counts."""
    query = select(EbayReturn).where(EbayReturn.kind.in_(KINDS))
    if account_id is not None:
        query = query.where(EbayReturn.account_id == account_id)
    sources = {r.return_ref: r for r in db.scalars(query)}
    threads = {t.source_ref: t for t in db.scalars(select(SupportThread).where(SupportThread.channel == "ebay",
                                                                                SupportThread.source.in_(KINDS)))}
    added = reopened = closed = 0
    for ref, row in sources.items():
        thread = threads.get(ref)
        if thread is None:
            if not is_open(row.status):
                continue
            thread = SupportThread(channel="ebay", source=row.kind, source_ref=ref, status="new")
            db.add(thread)
            threads[ref] = thread
            added += 1
        changed_status = thread.ebay_status != (row.status or None)
        thread.source = row.kind
        thread.ebay_status = row.status or None
        thread.order_ref = row.order_ref or thread.order_ref or None
        thread.item_ref = row.item_ref or None
        thread.opened_at = row.opened_at
        thread.sku, thread.title = _item(db, row)
        if not is_open(row.status):
            if thread.status in OPEN_THREADS:
                thread.status = "closed"
                closed += 1
        elif thread.status == "closed" or (thread.status in ("done", "rejected") and changed_status
                                           and not buyer_turn(row.status)):
            thread.status = "new"  # open again on eBay, or the case moved on: back in the queue
            reopened += 1
    for ref, thread in threads.items():
        if ref not in sources and thread.status in OPEN_THREADS:
            thread.status = "closed"  # gone from eBay's lists
            closed += 1
    db.flush()
    return {"added": added, "reopened": reopened, "closed": closed}


def parse_fulfilment(payload: dict) -> tuple[str | None, dt.date | None]:
    """The first fulfilment's tracking number and shipped date (nothing else is kept)."""
    for fulfilment in payload.get("fulfillments") or []:
        number = str(fulfilment.get("shipmentTrackingNumber") or "").strip()[:60]
        shipped = str(fulfilment.get("shippedDate") or "")[:10]
        try:
            day = dt.date.fromisoformat(shipped) if shipped else None
        except ValueError:
            day = None
        if number:
            return number, day
    return None, None


def fetch_tracking(db: Session, client=None) -> int:
    """Tracking for open threads that don't have it yet: one eBay call each (capped a run), through
    the eBay account the case came from (its ebay_returns row), so no setting can point elsewhere."""
    from app.services import ebay

    from app.support.ebay import messages

    wanted = list(db.scalars(select(SupportThread).where(
        SupportThread.channel == "ebay", SupportThread.source.in_((*KINDS, "message")), SupportThread.status.in_(OPEN_THREADS),
        SupportThread.tracking_number.is_(None),
        SupportThread.order_ref.is_not(None)).order_by(SupportThread.id).limit(MAX_TRACKING_LOOKUPS)))
    owners = dict(db.execute(select(EbayReturn.return_ref, EbayReturn.account_id)
                             .where(EbayReturn.return_ref.in_([t.source_ref for t in wanted]))).all()) if wanted else {}
    # A message conversation's order was found through the account that reads the messages.
    readers = messages._accounts(db)
    for t in wanted:
        if t.source == "message" and readers:
            owners[t.source_ref] = readers[0].id
    clients: dict[int, object] = {}
    found = 0
    for thread in wanted:
        if thread.tracking_checked_at is not None and _now() - _aware(thread.tracking_checked_at) < dt.timedelta(hours=12):
            continue
        account_id = owners.get(thread.source_ref)
        acct = db.get(EbayAccount, account_id) if account_id else None
        if acct is None or acct.status == "replaced":
            log.warning("Support: tracking for %s not read: its eBay account isn't connected", thread.source_ref)
            continue
        try:
            api = client or clients.setdefault(acct.id, ebay.Client(db, acct))
            response = api.request("GET", FULFILMENT_PATH.format(order=thread.order_ref),
                                   scope="https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly")
            payload = response.json() if response.status_code == 200 else {}
        except Exception as error:  # noqa: BLE001 - one order's tracking never stops the run
            # Not read (e.g. the connection needs reconnecting): tried again at the next check.
            log.warning("Support: tracking for %s not read: %s %s", thread.source_ref, type(error).__name__, str(error)[:200])
            continue
        thread.tracking_checked_at = _now()  # eBay answered: not asked again for 12 hours
        number, shipped = parse_fulfilment(payload)
        if number:
            thread.tracking_number, thread.shipped_on = number, shipped
            thread.carrier = carrier_from_tracking(number)
            found += 1
        else:
            log.info("Support: no tracking on eBay for %s's order", thread.source_ref)
    db.flush()
    return found


def read_status(payload: dict, source: str) -> str | None:
    """The parcel's current status in eBay's answer for one inquiry or case (its
    shipmentTrackingDetails.currentStatus), or None. Nothing else of the answer is kept."""
    if not isinstance(payload, dict):
        return None
    for holder in (payload.get(HISTORY_KEYS.get(source, "")), payload.get("inquiryDetails"), payload):
        details = holder.get("shipmentTrackingDetails") if isinstance(holder, dict) else None
        if isinstance(details, list):
            details = details[0] if details else None
        if isinstance(details, dict) and str(details.get("currentStatus") or "").strip():
            return str(details["currentStatus"]).strip()[:60]
    return None


NOT_DELIVERED = ("NOT", "FAIL", "ATTEMPT", "UNDELIVER", "WRONG", "RETURN", "EXCEPTION")


def delivered(status: str | None) -> bool:
    """eBay's tracking says the parcel was delivered (to the buyer's address, nothing else)."""
    text = "_".join((status or "").upper().replace("-", " ").split())
    return text.startswith("DELIVERED") and not any(word in text for word in NOT_DELIVERED)


def status_label(status: str | None) -> str:
    """eBay's status in words, e.g. IN_TRANSIT → In transit."""
    return (status or "").replace("_", " ").strip().capitalize() or "Not available"


def fetch_status(db: Session, client=None) -> int:
    """At every check: each open inquiry's and case's parcel status as eBay tracks it (one eBay
    call each, capped a run), through the eBay account the case came from. A message conversation
    about the same order shows it too. Returns how many were read."""
    from app.services import ebay

    now = _now()
    wanted = [t for t in db.scalars(select(SupportThread).where(
        SupportThread.channel == "ebay", SupportThread.source.in_(KINDS), SupportThread.status.in_(OPEN_THREADS))
        .order_by(SupportThread.id))
        if t.tracking_status_at is None or now - _aware(t.tracking_status_at) >= STATUS_EVERY][:MAX_STATUS_LOOKUPS]
    owners = dict(db.execute(select(EbayReturn.return_ref, EbayReturn.account_id)
                             .where(EbayReturn.return_ref.in_([t.source_ref for t in wanted]))).all()) if wanted else {}
    clients: dict[int, object] = {}
    read = 0
    for thread in wanted:
        acct = db.get(EbayAccount, owners[thread.source_ref]) if owners.get(thread.source_ref) else None
        if acct is None or acct.status == "replaced":
            continue
        ref = thread.source_ref.split("-", 1)[-1]
        try:
            api = client or clients.setdefault(acct.id, ebay.Client(db, acct))
            response = api.request("GET", DETAIL_PATHS[thread.source].format(id=ref), auth_scheme="IAF",
                                   headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "Content-Type": "application/json"})
            payload = response.json() if response.status_code == 200 else {}
        except Exception as error:  # noqa: BLE001 - one case's status never stops the run
            log.warning("Support: tracking status for %s not read: %s %s", thread.source_ref, type(error).__name__,
                        str(error)[:200])
            continue
        thread.tracking_status, thread.tracking_status_at = read_status(payload, thread.source), now
        read += 1
    # A conversation about an order that has an open case: the case's status.
    by_order = {t.order_ref: t for t in db.scalars(select(SupportThread).where(
        SupportThread.channel == "ebay", SupportThread.source.in_(KINDS), SupportThread.order_ref.is_not(None),
        SupportThread.tracking_status_at.is_not(None)).order_by(SupportThread.tracking_status_at))}
    if by_order:
        for thread in db.scalars(select(SupportThread).where(
                SupportThread.channel == "ebay", SupportThread.source == "message", SupportThread.status.in_(OPEN_THREADS),
                SupportThread.order_ref.in_(list(by_order)))):
            case = by_order[thread.order_ref]
            thread.tracking_status, thread.tracking_status_at = case.tracking_status, case.tracking_status_at
    db.flush()
    return read


def _aware(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


def suggest_due(db: Session, today: dt.date, client=None, limit: int = MAX_CALLS_PER_RUN) -> dict:
    """One suggestion for each open thread that's new or whose facts changed."""
    made = waiting = 0
    reason = None
    for thread in db.scalars(select(SupportThread).where(SupportThread.channel == "ebay", SupportThread.source != "notice",
                                                         SupportThread.status.in_(OPEN_THREADS)).order_by(SupportThread.id)):
        current = facts_hash(thread)
        if thread.source == "message" and thread.messages and thread.messages[-1].from_us:
            thread.status = "with_buyer"  # we wrote last: no suggestion until the buyer answers
            continue
        if buyer_turn(thread.ebay_status):
            thread.status = "with_buyer"  # our turn again when eBay's status changes
            continue
        if thread.status in ("proposed", "with_buyer") and thread.facts_hash == current and thread.proposal:
            from app.support import sending

            # Sent already (approved or by itself): waits for the buyer or eBay to move.
            thread.status = "with_buyer" if sending.answered(thread) else "proposed"
            continue
        if made >= limit:
            break
        try:
            ai.suggest(db, thread, today, client=client)
        except ai.Unavailable as why:
            thread.status, reason = "waiting", str(why)
            waiting += 1
            if why.stop:
                break  # the same for every case (no key, the key refused, the budget used up): don't try the rest
            continue
        thread.status, thread.facts_hash = "proposed", current
        made += 1
    db.flush()
    return {"suggested": made, "waiting": waiting, "reason": reason}


def check(db: Session, today: dt.date, ai_client=None, ebay_client=None, message_client=None) -> dict:
    """The whole run: cases, messages, their orders and tracking, suggestions."""
    from app.support.ebay import messages

    result = sync(db)
    result.update(messages.sync(db, message_client))
    result["orders_linked"] = link_orders(db, ebay_client)
    result["tracking"] = fetch_tracking(db, ebay_client)
    result["tracking_status"] = fetch_status(db, ebay_client)
    result.update(suggest_due(db, today, ai_client))
    result["quiet_done"] = close_quiet(db)
    from app.support import sending

    result["auto_sent"] = sending.auto_send_due(db, ebay_client)
    return result


def close_quiet(db: Session, now: dt.datetime | None = None) -> int:
    """Conversations the assistant says need nothing (priority none) and with no message for
    QUIET_DAYS days move to Done, with a note. A new message from the buyer opens them again."""
    cutoff = (now or _now()) - dt.timedelta(days=QUIET_DAYS)
    closed = 0
    for thread in db.scalars(select(SupportThread).where(SupportThread.channel == "ebay", SupportThread.source == "message",
                                                         SupportThread.status == "proposed")):
        p = thread.proposal
        when = thread.last_message_at
        if p is None or p.priority != "none" or when is None or _aware(when) > cutoff:
            continue
        db.add(SupportReview(thread_id=thread.id, proposal_id=p.id, decision="done", user_id=None, at=_now(),
                             note=f"Automatically: nothing to do and no new message for {QUIET_DAYS} days."))
        thread.status = "done"
        closed += 1
    db.flush()
    return closed


def follow_up(db: Session, thread: SupportThread, today: dt.date, client=None):
    """A person asks the assistant whether to follow up on a conversation where we wrote last
    (one call, counted in the monthly cap). The conversation stays waiting for the buyer."""
    if thread.source != "message":
        raise ReviewError("Only for message conversations.")
    proposal = ai.suggest(db, thread, today, client=client, follow_up=True)
    thread.facts_hash = facts_hash(thread)
    return proposal


def queue(db: Session, sources: tuple[str, ...] = KINDS) -> list[SupportThread]:
    """The open threads (cases by default), the soonest to answer first."""
    rows = list(db.scalars(select(SupportThread).where(SupportThread.channel == "ebay", SupportThread.source.in_(sources),
                                                       SupportThread.status.in_(OPEN_THREADS))))
    return sorted(rows, key=lambda t: (t.status == "with_buyer", t.source != "case",
                                       _aware(t.opened_at) if t.opened_at else _now()))


def recent(db: Session, limit: int = 20, sources: tuple[str, ...] = KINDS) -> list[SupportThread]:
    return list(db.scalars(select(SupportThread).where(SupportThread.channel == "ebay", SupportThread.source.in_(sources),
                                                       SupportThread.status.not_in(OPEN_THREADS))
                           .order_by(SupportThread.updated_at.desc(), SupportThread.id.desc()).limit(limit)))


class ReviewError(ValueError):
    """Shown to the person; nothing was saved."""


def review(db: Session, thread: SupportThread, decision: str, note: str, user: User | None) -> SupportReview:
    """A person's decision on a suggestion: done (handled on eBay), rejected (with why: the record
    that later shows how good the suggestions are) or a carrier claim started."""
    if decision not in DECISIONS:
        raise ReviewError("Choose done, rejected or carrier claim.")
    note = (note or "").strip()[:2000]
    if decision == "rejected" and not note:
        raise ReviewError("Say why the suggestion is rejected: it's how the playbook gets better.")
    proposal = thread.proposal
    row = SupportReview(thread_id=thread.id, proposal_id=proposal.id if proposal else None, decision=decision,
                        note=note or None, user_id=user.id if user else None, at=_now())
    db.add(row)
    thread.status = "rejected" if decision == "rejected" else "done"
    db.flush()
    return row


def claim_prefill(thread: SupportThread) -> dict:
    """A new carrier claim's form filled in from the case."""
    return {key: value for key, value in {
        "carrier": thread.carrier or "other", "tracking_number": thread.tracking_number, "platform": "ebay",
        "order_id": thread.order_ref, "sku": thread.sku,
        "shipped_on": thread.shipped_on.isoformat() if thread.shipped_on else None}.items() if value}


ORDERS_PATH = "/sell/fulfillment/v1/order"
ORDER_DAYS = 120  # orders this far back are matched to conversations
ORDER_PAGE = 200
MAX_ORDER_PAGES = 10


def recent_orders(db: Session, client=None) -> list[tuple[str, str, set[str], str]]:
    """eBay's orders of the last ORDER_DAYS days, newest first, as (order ID, the buyer's username in
    lower case, the listings' item IDs, created). Read for matching only: nothing of it is kept."""
    from app.services import ebay
    from app.support.ebay import messages

    readers = messages._accounts(db)
    if not readers:
        return []
    api = client or ebay.Client(db, readers[0])
    since = (_now() - dt.timedelta(days=ORDER_DAYS)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    found = []
    for page in range(MAX_ORDER_PAGES):
        response = api.request("GET", ORDERS_PATH, params={"filter": f"creationdate:[{since}..]", "limit": ORDER_PAGE,
                                                           "offset": page * ORDER_PAGE},
                               scope="https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly")
        if response.status_code != 200:
            raise RuntimeError(f"eBay answered {response.status_code}")
        payload = response.json()
        for order in payload.get("orders") or []:
            items = {str(line.get("legacyItemId") or "") for line in order.get("lineItems") or []}
            found.append((str(order.get("orderId") or "")[:100], str((order.get("buyer") or {}).get("username") or "").strip().lower(),
                          items, str(order.get("creationDate") or "")))
        if len(payload.get("orders") or []) < ORDER_PAGE:
            break
    return sorted(found, key=lambda o: o[3], reverse=True)


def link_orders(db: Session, client=None) -> int:
    """Each open message conversation gets its order: from eBay's orders of the last 120 days (read
    in one go, a few pages), the buyer's order of the conversation's listing; or, when the
    conversation isn't about a listing (or no order of it matches), the buyer's only order. The
    buyer's username is only compared, never kept from eBay's answer; the order ID is kept."""
    wanted = list(db.scalars(select(SupportThread).where(
        SupportThread.channel == "ebay", SupportThread.source == "message", SupportThread.status.in_(OPEN_THREADS),
        SupportThread.order_ref.is_(None), SupportThread.buyer.is_not(None))))
    if not wanted:
        return 0
    try:
        orders = recent_orders(db, client)
    except Exception as error:  # noqa: BLE001 - the rest of the check carries on
        log.warning("Support: eBay's orders not read: %s %s", type(error).__name__, str(error)[:200])
        return 0
    linked = 0
    for thread in wanted:
        who = (thread.buyer or "").strip().lower()
        theirs = [o for o in orders if o[1] == who and o[0]]
        match = next((o for o in theirs if thread.item_ref and thread.item_ref in o[2]), None)
        if match is None and len(theirs) == 1:
            match = theirs[0]
        if match:
            thread.order_ref = match[0]
            thread.tracking_checked_at = None  # its tracking next, in the same run
            linked += 1
    db.flush()
    return linked
