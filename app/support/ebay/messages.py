"""Support → eBay, step 3b: the seller's eBay messages in the inbox (eBay's Message API).

Reading only here: the two GETs below. Nothing is archived or marked read; the one call that
sends (a reply, after the owner's levels allow it) is app/support/sending.py's. Both go through
the connected seller's own sign-in, which needs the commerce.message permission (granted on
eBay's consent page when the eBay account is reconnected).

- FROM_MEMBERS conversations (buyers and other members) become threads with source "message";
  FROM_EBAY ones (eBay's own messages) become threads with source "notice".
- Only the last RETENTION_DAYS (90) are read and kept. A conversation's messages are read again
  only when its latest message changed.
- Buyer data (the other party's username, the messages) is kept at most 90 days and forgotten at
  once when eBay's account deletion notification names that buyer: the privacy Holder below.

Where each stands (the inbox's badges): a member conversation needs an answer when the other
party wrote last, waits for the buyer when we did; an eBay notice needs a look while it's unread
on eBay. Done, from Decide, holds until a new message arrives.
"""
import datetime as dt
import json
import logging

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.ebay_models import EbayAccount, EbayListing
from app.models import SyncRun
from app.support import privacy
from app.support.models import OPEN_THREADS, SupportMessage, SupportThread

log = logging.getLogger(__name__)

PATH = "/commerce/message/v1/conversation"
TYPES = {"FROM_MEMBERS": "message", "FROM_EBAY": "notice"}
PREFIX = {"message": "MSG-", "notice": "EBAY-"}
JOBS = {"message": "support_messages", "notice": "support_notices"}  # their runs, in sync_runs
PAGE = 50  # eBay's maximum
MAX_PAGES = 6  # conversations listed a run, per kind: 300
MAX_READS = 80  # conversations whose messages are read a run, per kind (the rest at the next check)
MAX_MESSAGE_PAGES = 4  # 200 messages a conversation
SELLER_FALLBACK = "homiely"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _aware(value: dt.datetime | None) -> dt.datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value


def _when(value) -> dt.datetime | None:
    try:
        return _aware(dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))) if value else None
    except ValueError:
        return None


def _text(value, size: int) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text[:size] or None


def _get(api, params: dict, conversation_id: str | None = None) -> dict:
    """One read from eBay's Message API (GET only)."""
    from app.services import ebay

    path = PATH + (f"/{conversation_id}" if conversation_id else "")
    response = api.request("GET", path, params=params, scope=ebay.MESSAGE_SCOPE,
                           headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB"})
    data = response.json()
    return data if isinstance(data, dict) else {}


def _accounts(db: Session) -> list[EbayAccount]:
    from app.services import ebay

    return [a for a in db.scalars(select(EbayAccount).where(EbayAccount.status == "connected").order_by(EbayAccount.id))
            if ebay.has(a, ebay.MESSAGE_SCOPE)]


def permission_missing(db: Session) -> bool:
    """No connected eBay account has granted the messages permission (reconnect to grant it)."""
    connected = db.scalar(select(func.count()).select_from(EbayAccount).where(EbayAccount.status == "connected")) or 0
    return bool(connected) and not _accounts(db)


def list_conversations(api, kind: str, since: dt.datetime) -> list[dict]:
    """The conversations of one kind with a message since `since`, newest first as eBay gives them."""
    eb_type = next(k for k, v in TYPES.items() if v == kind)
    found: list[dict] = []
    for page in range(MAX_PAGES):
        params = {"conversation_type": eb_type, "limit": str(PAGE), "offset": str(page * PAGE)}
        if kind == "message":  # eBay allows the dates only for member conversations
            params["start_time"] = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        data = _get(api, params)
        rows = [c for c in data.get("conversations") or [] if isinstance(c, dict) and c.get("conversationId")]
        old = 0
        for row in rows:
            latest = _when((row.get("latestMessage") or {}).get("createdDate")) or _when(row.get("createdDate"))
            if latest is not None and latest < since:
                old += 1
                continue
            found.append(row)
        if not data.get("next") or not rows or old == len(rows):
            break
    return found


def read_messages(api, kind: str, conversation_id: str) -> list[dict]:
    eb_type = next(k for k, v in TYPES.items() if v == kind)
    messages: list[dict] = []
    for page in range(MAX_MESSAGE_PAGES):
        data = _get(api, {"conversation_type": eb_type, "limit": str(PAGE), "offset": str(page * PAGE)}, conversation_id)
        rows = [m for m in data.get("messages") or [] if isinstance(m, dict) and m.get("messageId")]
        messages.extend(rows)
        if not data.get("next") or not rows:
            break
    return messages


def _item(db: Session, item_id: str | None) -> tuple[str | None, str | None]:
    if not item_id:
        return None, None
    found = db.execute(select(EbayListing.sku, EbayListing.title).where(EbayListing.item_id == item_id).limit(1)).first()
    return (found[0] or None, found[1] or None) if found else (None, None)


def _media(row: dict) -> str | None:
    kept = [{"name": _text(m.get("mediaName"), 200), "type": _text(m.get("mediaType"), 20), "url": _text(m.get("mediaUrl"), 1000)}
            for m in row.get("messageMedia") or [] if isinstance(m, dict) and str(m.get("mediaUrl") or "").startswith("https://")]
    return json.dumps(kept) if kept else None


def store(db: Session, kind: str, seller: str, conversation: dict, rows: list[dict], since: dt.datetime) -> SupportThread | None:
    """One conversation and its messages (the last 90 days) into the inbox; its status worked out."""
    ref = (PREFIX[kind] + str(conversation["conversationId"]))[:120]
    thread = db.scalar(select(SupportThread).where(SupportThread.channel == "ebay", SupportThread.source_ref == ref))
    kept = []
    for row in rows:
        sent = _when(row.get("createdDate"))
        if sent is None or sent < since:
            continue
        sender = _text(row.get("senderUsername"), 200)
        kept.append((row, sent, sender, kind == "message" and (sender or "").lower() == seller.lower()))
    if not kept:
        return thread
    kept.sort(key=lambda k: k[1])
    if thread is None:
        thread = SupportThread(channel="ebay", source=kind, source_ref=ref, status="new", unread=0)
        db.add(thread)
        db.flush()
    known = set(db.scalars(select(SupportMessage.message_id).where(SupportMessage.thread_id == thread.id)))
    for row, sent, sender, ours in kept:
        message_id = str(row["messageId"])[:100]
        if message_id in known:
            continue
        db.add(SupportMessage(thread_id=thread.id, message_id=message_id, from_us=ours, sender=sender,
                              subject=_text(row.get("subject"), 500), body=_text(row.get("messageBody"), 20000),
                              media=_media(row), sent_at=sent))
        known.add(message_id)
    last_row, last_at, last_sender, last_ours = kept[-1]
    changed = thread.last_message_id != str(last_row["messageId"])[:100]
    if kind == "message":
        others = [s for _, _, s, ours in kept if s and not ours]
        if others:
            thread.buyer = others[-1]
        else:  # only our messages so far: the other party is who we wrote to
            thread.buyer = _text(last_row.get("recipientUsername"), 200) or thread.buyer
    thread.title = _text(conversation.get("conversationTitle"), 500) or thread.title
    if str(conversation.get("referenceType") or "").upper() == "LISTING":
        thread.item_ref = _text(conversation.get("referenceId"), 40)
        sku, title = _item(db, thread.item_ref)
        thread.sku = sku or thread.sku
        thread.title = thread.title or title
    thread.opened_at = thread.opened_at or kept[0][1]
    thread.last_message_id, thread.last_message_at = str(last_row["messageId"])[:100], last_at
    thread.unread = int(conversation.get("unreadCount") or 0)
    thread.ebay_status = None
    # Where it stands. Done / rejected hold until something new arrives.
    if thread.status in ("done", "rejected") and not changed:
        return thread
    if kind == "notice":
        thread.status = "new" if thread.unread else "closed"
    elif last_ours:
        thread.status = "with_buyer"
    elif changed or thread.status not in OPEN_THREADS or thread.status == "with_buyer":
        thread.status = "new"
    return thread


def _run(db: Session, job: str, started: dt.datetime, rows: int, error: str | None) -> None:
    db.add(SyncRun(job=job, started_at=started, finished_at=_now(), status="failed" if error else "success",
                   rows=rows, error=error))


def sync(db: Session, client=None) -> dict:
    """Read both kinds for every connected account with the permission; one sync_runs row per kind.
    A failure in one kind (e.g. the permission was withdrawn) never stops the other or the cases."""
    from app.services import ebay

    since = privacy.cutoff()
    accounts = _accounts(db)
    result = {"messages": 0, "notices": 0}
    for kind, job in JOBS.items():
        started, stored, error = _now(), 0, None
        if not accounts:
            error = "No eBay account has the messages permission: reconnect eBay to grant it." if permission_missing(db) else None
            if error:
                _run(db, job, started, 0, error)
            continue
        for acct in accounts:
            seller = acct.seller_name or SELLER_FALLBACK
            try:
                api = client or ebay.Client(db, acct)
                conversations = list_conversations(api, kind, since)
                known = dict(db.execute(select(SupportThread.source_ref, SupportThread.last_message_id).where(
                    SupportThread.source_ref.in_([PREFIX[kind] + str(c["conversationId"]) for c in conversations]))).all()) \
                    if conversations else {}
                reads = 0
                for conversation in conversations:
                    ref = PREFIX[kind] + str(conversation["conversationId"])
                    latest = str((conversation.get("latestMessage") or {}).get("messageId") or "")
                    if ref in known and latest and known[ref] == latest:
                        thread = db.scalar(select(SupportThread).where(SupportThread.source_ref == ref))
                        if thread is not None:  # nothing new: only eBay's unread count may have moved
                            thread.unread = int(conversation.get("unreadCount") or 0)
                            if kind == "notice" and thread.status not in ("done", "rejected"):
                                thread.status = "new" if thread.unread else "closed"
                        continue
                    if reads >= MAX_READS:
                        continue  # the rest at the next check
                    reads += 1
                    rows = read_messages(api, kind, str(conversation["conversationId"]))
                    if store(db, kind, seller, conversation, rows, since) is not None:
                        stored += 1
            except Exception as exc:  # noqa: BLE001 - one kind's failure is recorded, the run goes on
                error = (str(exc) or type(exc).__name__)[:500]
                log.warning("Support: eBay %s not read: %s", kind, type(exc).__name__)
        db.flush()
        _run(db, job, started, stored, error)
        result["messages" if kind == "message" else "notices"] = stored
    db.flush()
    return result


# ---------------------------------------------------------------- privacy (90 days, account deletion)


def _delete_buyer(db: Session, buyer: privacy.Buyer) -> int:
    """Everything about one buyer: their conversations (and so their messages) and any message
    they sent elsewhere. eBay names them by username; the user ID and EIAS token aren't kept."""
    if not buyer.username:
        return 0
    name = buyer.username.lower()
    removed = _drop(db, list(db.scalars(select(SupportThread).where(func.lower(SupportThread.buyer) == name))))
    removed += db.execute(delete(SupportMessage).where(func.lower(SupportMessage.sender) == name)).rowcount or 0
    db.flush()
    return removed


def _purge(db: Session, before: dt.datetime) -> int:
    """Messages older than the cut-off; then conversations with none left (their drafts with them)."""
    removed = db.execute(delete(SupportMessage).where(SupportMessage.sent_at < before)).rowcount or 0
    empty = select(SupportMessage.id).where(SupportMessage.thread_id == SupportThread.id).exists()
    removed += _drop(db, list(db.scalars(select(SupportThread).where(
        SupportThread.source.in_(tuple(TYPES.values())), ~empty,
        or_(SupportThread.last_message_at.is_(None), SupportThread.last_message_at < before)))))
    db.flush()
    return removed


def _drop(db: Session, threads: list[SupportThread]) -> int:
    """Whole conversations, with their messages, suggestions (drafts can name the buyer) and decisions."""
    count = 0
    for thread in threads:
        count += 1 + len(thread.messages)
        db.delete(thread)
    db.flush()
    return count


# Added to privacy.HOLDERS by privacy._load(), before any deletion or purge.
HOLDER = privacy.Holder("support_messages", _delete_buyer, _purge)
