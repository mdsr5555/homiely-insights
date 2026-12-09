"""Support → eBay: sending replies to buyers (the permission gate and the only write tool).

Nothing reaches eBay except through send(), and send() refuses unless every check passes:
- SUPPORT_ALLOW_WRITES is on (only ever on production: dev and staging share the production
  eBay keyset, so they must never send);
- the conversation can be answered by an app: an item not received inquiry (eBay's Post-Order
  send_message) or a customer message (eBay's Message API). eBay has no call to reply on a case
  escalated to eBay: those are answered on eBay's own case page;
- the suggestion's case type is at the level needed: Level 1 to send when a person approves it,
  Level 2 to send by itself. Levels are set only by the owner (Settings → Support autonomy); nothing
  here or anywhere else raises one;
- no reply went to the same buyer (conversation) in the last 2 hours.

Sending by itself (Level 2) is allowed for AUTO_TYPES only (the owner's decision, 9 December
2026: "not received" when eBay's tracking says delivered) and needs more, all in code:
- eBay's tracking status, read in the last 2 hours, says delivered;
- the assistant is highly confident, recommends a reply, and flags nothing for a person;
- the reply has no placeholders; the order isn't refunded or cancelled;
- the buyer mentions nothing risky (legal action, Trading Standards, a chargeback…);
- it's the conversation's first automatic reply, and no more than AUTO_PER_DAY a day.
Anything else stays for a person. No refunds: there is no refund tool.
"""
import datetime as dt
import logging
import re

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User
from app.support import privacy
from app.support.models import (CASE_TYPES, LEVELS, SupportAutonomy, SupportMessage, SupportReview, SupportSend,
                                SupportThread, tidy_reply)

log = logging.getLogger(__name__)

AUTO_TYPES = ("inr_delivered",)  # the only case type that may send by itself (Level 2)
SENDABLE = ("inquiry", "message")
GAP = dt.timedelta(hours=2)  # never more than one reply to the same buyer within this
STATUS_FRESH = dt.timedelta(hours=2)  # eBay's tracking status must be this recent to send by itself
AUTO_PER_DAY = 10
MAX_CHARS = 2000  # eBay's limit for a message
INQUIRY_SEND_PATH = "/post-order/v2/inquiry/{id}/send_message"
MESSAGE_SEND_PATH = "/commerce/message/v1/send_message"
# Words that always leave a conversation for a person, whatever its level.
RISKY = ("trading standards", "solicitor", "lawyer", "legal", "court", "small claims", "chargeback", "charge back",
         "police", "fraud", "scam", "ombudsman", "report you", "bank", "paypal dispute")


class SendError(ValueError):
    """Not sent: shown to the person (or logged for an automatic send)."""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _aware(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


def writes_allowed() -> bool:
    return bool(get_settings().support_allow_writes)


# ---------------------------------------------------------------- autonomy levels (the owner's)


def max_level(case_type: str) -> int:
    return 2 if case_type in AUTO_TYPES else 1


def level(db: Session, case_type: str | None) -> int:
    row = db.get(SupportAutonomy, case_type) if case_type else None
    return min(row.level, max_level(case_type)) if row else 0


def levels(db: Session) -> dict[str, SupportAutonomy | None]:
    rows = {r.case_type: r for r in db.scalars(select(SupportAutonomy))}
    return {key: rows.get(key) for key in CASE_TYPES}


def set_level(db: Session, case_type: str, new: int, user: User) -> SupportAutonomy:
    """The owner sets a case type's level (Settings → Support autonomy). Never called by the app."""
    if case_type not in CASE_TYPES:
        raise SendError("Unknown case type.")
    if new not in LEVELS or new > max_level(case_type):
        raise SendError(f"{CASE_TYPES[case_type]} can go up to Level {max_level(case_type)} only.")
    row = db.get(SupportAutonomy, case_type)
    if row is None:
        row = SupportAutonomy(case_type=case_type, level=new)
        db.add(row)
    row.level, row.updated_by_id, row.updated_at = new, user.id, _now()
    db.flush()
    return row


# ---------------------------------------------------------------- the gate


def answered(thread: SupportThread) -> bool:
    """This suggestion was already sent: nothing to do until the buyer or eBay moves."""
    p = thread.proposal
    return p is not None and any(s.outcome == "sent" and s.proposal_id == p.id for s in thread.sends)


def _sent_recently(db: Session, thread: SupportThread, now: dt.datetime) -> bool:
    since = now - GAP
    same = [thread.id]
    if thread.buyer:  # the same buyer in another conversation
        same += list(db.scalars(select(SupportThread.id).where(func.lower(SupportThread.buyer) == thread.buyer.lower())))
    return bool(db.scalar(select(func.count(SupportSend.id)).where(
        SupportSend.thread_id.in_(same), SupportSend.outcome == "sent", SupportSend.at >= since)))


def _risky(thread: SupportThread) -> str | None:
    texts = [m.body or "" for m in thread.messages if not m.from_us][-3:] if thread.source == "message" else []
    text = " ".join(texts).lower()
    return next((word for word in RISKY if re.search(r"\b" + re.escape(word) + r"\b", text)), None)


def refusal(db: Session, thread: SupportThread, auto: bool = False, now: dt.datetime | None = None) -> str | None:
    """Why this conversation's reply can't be sent now (None: it can)."""
    from app.support.ebay import cases

    now = now or _now()
    if not writes_allowed():
        return "Sending is off on this server (SUPPORT_ALLOW_WRITES is false): copy the reply into eBay instead."
    if thread.channel != "ebay" or thread.source not in SENDABLE:
        return ("eBay has no way for apps to reply on a case escalated to eBay: reply on eBay's case page."
                if thread.source == "case" else "Only item not received inquiries and customer messages can be sent from here.")
    if thread.status not in ("new", "proposed", "waiting") or answered(thread):
        return "Not waiting for our reply: we wrote last."
    p = thread.proposal
    if p is None:
        return "No suggestion yet."
    has, need = level(db, p.case_type), 2 if auto else 1
    if has < need:
        return (f"\"{CASE_TYPES.get(p.case_type, p.case_type)}\" is at Level {has}: only the owner can change it, in "
                "Settings → Support autonomy.")
    if thread.facts_hash and thread.facts_hash != cases.facts_hash(thread):
        return "The suggestion is out of date: a new one comes at the next check."
    if _sent_recently(db, thread, now):
        return "A reply went to this buyer less than 2 hours ago."
    if auto:
        return _auto_refusal(db, thread, now)
    return None


def _auto_refusal(db: Session, thread: SupportThread, now: dt.datetime) -> str | None:
    from app.support import ai
    from app.support.ebay import cases

    p = thread.proposal
    if p.case_type not in AUTO_TYPES:
        return "Only \"not received, tracking shows delivered\" is sent by itself."
    if not cases.delivered(thread.tracking_status):
        return "eBay's tracking doesn't say delivered."
    if thread.tracking_status_at is None or now - _aware(thread.tracking_status_at) > STATUS_FRESH:
        return "eBay's tracking status wasn't read in the last 2 hours."
    if not thread.tracking_number:
        return "No tracking number on the order."
    if p.action != "reply" or p.confidence != "high" or p.needs_human:
        return "The assistant isn't sure enough, or wants a person to decide."
    reply = p.reply
    if not reply or "[" in reply or "]" in reply or len(reply) > MAX_CHARS:
        return "The reply isn't complete (empty, a placeholder or too long)."
    state = (ai.order_state(thread) or "").upper()
    if "REFUND" in state or "CANCEL" in state:
        return "The order was refunded or cancelled."
    if word := _risky(thread):
        return f"The buyer mentions \"{word}\": for a person to answer."
    if any(s.mode == "auto" and s.outcome == "sent" for s in thread.sends):
        return "This conversation already had an automatic reply: the next one is for a person."
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today = db.scalar(select(func.count(SupportSend.id)).where(
        SupportSend.mode == "auto", SupportSend.outcome == "sent", SupportSend.at >= today)) or 0
    if sent_today >= AUTO_PER_DAY:
        return f"Today's {AUTO_PER_DAY} automatic replies have been sent: the rest wait for a person."
    return None


# ---------------------------------------------------------------- the write tool


def _account(db: Session, thread: SupportThread):
    """The eBay account the conversation belongs to (the one the case came from, or that reads messages)."""
    from app.ebay_models import EbayAccount, EbayReturn
    from app.support.ebay import messages

    if thread.source == "message":
        readers = messages._accounts(db)
        return readers[0] if readers else None
    owner = db.scalar(select(EbayReturn.account_id).where(EbayReturn.return_ref == thread.source_ref).limit(1))
    acct = db.get(EbayAccount, owner) if owner else None
    return acct if acct is not None and acct.status != "replaced" else None


def _post(db: Session, thread: SupportThread, text: str, client=None) -> str | None:
    """Send the text on eBay; returns eBay's message ID for a message (None for an inquiry)."""
    from app.services import ebay

    acct = _account(db, thread)
    if acct is None and client is None:
        raise SendError("The eBay account for this conversation isn't connected (Connected accounts → eBay).")
    api = client or ebay.Client(db, acct)
    ref = thread.source_ref.split("-", 1)[-1]
    if thread.source == "inquiry":
        api.request("POST", INQUIRY_SEND_PATH.format(id=ref), auth_scheme="IAF", json={"message": {"content": text}},
                    headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "Content-Type": "application/json"})
        return None
    response = api.request("POST", MESSAGE_SEND_PATH, scope=ebay.MESSAGE_SCOPE, json={"conversationId": ref, "messageText": text},
                           headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "Content-Type": "application/json"})
    try:
        data = response.json()
    except ValueError:
        data = {}
    return str((data or {}).get("messageId") or "")[:100] or None


def send(db: Session, thread: SupportThread, text: str | None = None, user: User | None = None, note: str = "",
         auto: bool = False, client=None) -> SupportSend:
    """Send the reply (the suggestion's, or the person's edited text) on eBay, after the gate."""
    if why := refusal(db, thread, auto=auto):
        raise SendError(why)
    p = thread.proposal
    body = tidy_reply(text if text is not None else p.reply)
    if not body:
        raise SendError("Write a reply first.")
    if len(body) > MAX_CHARS:
        raise SendError(f"eBay takes at most {MAX_CHARS} characters: shorten the reply.")
    edited = body != p.reply
    note = (note or "").strip()[:2000]
    if edited and not note and not auto:
        raise SendError("You changed the reply: say why in one line (it's how the playbook gets better).")
    now = _now()
    row = SupportSend(thread_id=thread.id, proposal_id=p.id, case_type=p.case_type, mode="auto" if auto else "approved",
                      outcome="sent", body=body, edited=edited, user_id=user.id if user else None, at=now)
    try:
        message_id = _post(db, thread, body, client)
    except SendError:
        raise
    except Exception as error:  # noqa: BLE001 - recorded, shown, never retried by itself
        row.outcome, row.error = "failed", (str(error) or type(error).__name__)[:300]
        db.add(row)
        db.flush()
        log.warning("Support: reply to %s not sent: %s", thread.source_ref, type(error).__name__)
        raise SendError(f"eBay didn't take the reply: {row.error}") from None
    db.add(row)
    what = "Sent by itself (Level 2)" if auto else "Approved and sent"
    db.add(SupportReview(thread_id=thread.id, proposal_id=p.id, decision="sent", user_id=user.id if user else None, at=now,
                         note=f"{what}{' with changes: ' + note if edited else (': ' + note if note else '')}"))
    if thread.source == "message":  # shown in the conversation at once (eBay's next read finds it known)
        message_id = message_id or f"sent-{now.timestamp():.0f}"
        db.add(SupportMessage(thread_id=thread.id, message_id=message_id, from_us=True, body=body, sent_at=now))
        thread.last_message_id, thread.last_message_at = message_id, now
    thread.status = "with_buyer"
    db.flush()
    return row


def auto_send_due(db: Session, client=None) -> int:
    """At the end of each check: replies at Level 2 that pass every check go out. Returns how many."""
    if not writes_allowed():
        return 0
    allowed = [t for t in AUTO_TYPES if level(db, t) >= 2]
    if not allowed:
        return 0
    sent = 0
    for thread in db.scalars(select(SupportThread).where(
            SupportThread.channel == "ebay", SupportThread.source.in_(SENDABLE), SupportThread.status == "proposed")
            .order_by(SupportThread.id)):
        p = thread.proposal
        if p is None or p.case_type not in allowed or refusal(db, thread, auto=True) is not None:
            continue
        try:
            send(db, thread, auto=True, client=client)
            sent += 1
        except SendError as error:
            log.warning("Support: automatic reply to %s not sent: %s", thread.source_ref, str(error)[:200])
    db.flush()
    return sent


def history(db: Session, limit: int = 50) -> list[SupportSend]:
    return list(db.scalars(select(SupportSend).order_by(SupportSend.id.desc()).limit(limit)))


# ---------------------------------------------------------------- privacy (90 days)


def _purge(db: Session, before: dt.datetime) -> int:
    """Sent replies older than the cut-off (a buyer's conversation takes its own with it)."""
    removed = db.execute(delete(SupportSend).where(SupportSend.at < before)).rowcount or 0
    db.flush()
    return removed


# A buyer's replies go with their conversation (deleted by the messages Holder); older ones here.
HOLDER = privacy.Holder("support_sends", lambda db, buyer: 0, _purge)
