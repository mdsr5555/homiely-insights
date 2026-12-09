"""The Support tab: each channel's customer support (eBay first) and Carrier claims."""
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from urllib.parse import urlencode

from fastapi.responses import RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import User
from app.services import idempotency
from app.services.sales import local_today
from app.services import manual_sync
from app.support import ai, channels, claim_mail, claims, privacy, sending
from app.support.ebay import cases, deletion, messages
from app.support.models import (ACTIONS, CARRIERS, CASE_TYPES, DECISIONS, LEVELS, PLATFORMS, PRIORITIES, REASONS,
                                SEND_MODES, STATUSES, THREAD_STATUSES, CarrierClaim, DeletionDay, SupportThread)
from app.templating import flash, templates

router = APIRouter(prefix="/support", dependencies=[Depends(require("support.view"))])

CLAIM_FIELDS = claims.FIELDS


def _context(**extra) -> dict:
    return {"channels": channels.CHANNELS, "carriers": CARRIERS, "platforms": PLATFORMS, "reasons": REASONS,
            "statuses": STATUSES, **extra}


@router.get("")
def support_home():
    return RedirectResponse("/support/ebay", status_code=303)


# ---------------------------------------------------------------- Carrier claims (before /{channel})


def _carrier(value: str) -> str:
    return value if value in CARRIERS else "evri"


@router.get("/claims")
def claims_page(request: Request, carrier: str = "evri", view: str = "open", q: str = "", db: Session = Depends(get_db)):
    carrier = _carrier(carrier)
    view = view if view in claims.VIEWS else "open"
    today = local_today()
    return templates.TemplateResponse(request, "support/claims.html", _context(
        section="claims", carrier=carrier, view=view, views=claims.VIEWS, q=q[:100], today=today,
        rows=claims.rows(db, carrier, view, today, q[:100]), counts=claims.counts(db, today),
        mail_ready=claim_mail.configured(), mail_check=_last_check(db, "support_claims_mail"),
        mail_busy=manual_sync.busy(db)))


async def _form(request: Request) -> dict:
    data = await request.form()
    return {name: str(data.get(name) or "") for name in (*CLAIM_FIELDS, "form_token")}


def _form_page(request: Request, claim: CarrierClaim | None, form: dict, error: str | None = None, status_code: int = 200):
    return templates.TemplateResponse(request, "support/claim_form.html", _context(
        section="claims", claim=claim, form=form, error=error, carrier=form.get("carrier") or "evri"), status_code=status_code)


@router.get("/claims/new")
def new_claim(request: Request, carrier: str = "evri", _user: User = Depends(require("support.claims"))):
    form = {"carrier": _carrier(carrier), "platform": "ebay", "reason": "lost", "status": "not_started"}
    # Filled in from an eBay case (Start a carrier claim on the queue).
    for name in ("tracking_number", "order_id", "sku", "shipped_on"):
        if value := str(request.query_params.get(name) or "").strip()[:200]:
            form[name] = value
    return _form_page(request, None, form)


@router.post("/claims/new")
async def create_claim(request: Request, db: Session = Depends(get_db), user: User = Depends(require("support.claims"))):
    form = await _form(request)
    if (again := idempotency.claim(db, form["form_token"], user, "support:claim:new")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    try:
        claim = claims.create(db, form, user)
    except claims.ClaimError as exc:
        db.rollback()
        return _form_page(request, None, form, str(exc), 400)
    url = f"/support/claims/{claim.id}"
    idempotency.done(db, form["form_token"], url)
    flash(request, f"Added the {CARRIERS[claim.carrier]} claim for {claim.tracking_number}.")
    return RedirectResponse(url, status_code=303)


def _get(db: Session, claim_id: int) -> CarrierClaim:
    claim = db.get(CarrierClaim, claim_id)
    if claim is None:
        raise HTTPException(status_code=404)
    return claim


@router.post("/claims/check-mail")
def claims_check_mail(request: Request, carrier: str = Form("evri"), db: Session = Depends(get_db),
                      user: User = Depends(require("support.claims"))):
    """Read the carriers' new emails now (the worker does it within 15 seconds)."""
    try:
        manual_sync.request(db, "support_claims_mail", user)
    except manual_sync.ManualSyncError as exc:
        flash(request, str(exc))
    else:
        flash(request, "Reading the carriers' emails: it starts within 15 seconds. Reload this page in a minute.")
    return RedirectResponse(f"/support/claims?carrier={_carrier(carrier)}", status_code=303)


@router.get("/claims/{claim_id}")
def claim_page(claim_id: int, request: Request, db: Session = Depends(get_db)):
    claim = _get(db, claim_id)
    today = local_today()
    subject, body = claims.follow_up_email(claim, today)
    return templates.TemplateResponse(request, "support/claim.html", _context(
        section="claims", claim=claim, carrier=claim.carrier, row=claims.row(claim, today), today=today,
        follow_up_subject=subject, follow_up_body=body))


@router.post("/claims/{claim_id}/chased")
def claim_chased(claim_id: int, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require("support.claims"))):
    claim = _get(db, claim_id)
    claims.chased(db, claim, user, local_today())
    db.commit()
    flash(request, f"Noted. Next follow-up {claim.follow_up_on:%d/%m/%Y}.")
    return RedirectResponse(f"/support/claims/{claim.id}", status_code=303)


@router.post("/claims/{claim_id}/suggestion")
def claim_suggestion(claim_id: int, request: Request, decision: str = Form(""), db: Session = Depends(get_db),
                     user: User = Depends(require("support.claims"))):
    claim = _get(db, claim_id)
    try:
        claims.settle_suggestion(db, claim, decision == "confirm", user)
        db.commit()
    except claims.ClaimError as exc:
        flash(request, str(exc))
    return RedirectResponse(f"/support/claims/{claim.id}", status_code=303)


@router.get("/claims/{claim_id}/edit")
def edit_claim_page(claim_id: int, request: Request, db: Session = Depends(get_db),
                    _user: User = Depends(require("support.claims"))):
    claim = _get(db, claim_id)
    return _form_page(request, claim, claims.form_values(claim))


@router.post("/claims/{claim_id}/edit")
async def edit_claim(claim_id: int, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require("support.claims"))):
    claim = _get(db, claim_id)
    form = await _form(request)
    try:
        claims.update(db, claim, form, user)
    except claims.ClaimError as exc:
        db.rollback()
        return _form_page(request, db.get(CarrierClaim, claim_id), form, str(exc), 400)
    flash(request, "Saved the claim.")
    return RedirectResponse(f"/support/claims/{claim.id}", status_code=303)


@router.post("/claims/{claim_id}/status")
def claim_status(claim_id: int, request: Request, status: str = Form(""), note: str = Form(""),
                 db: Session = Depends(get_db), user: User = Depends(require("support.claims"))):
    claim = _get(db, claim_id)
    try:
        claims.change_status(db, claim, status or claim.status, note, user)
    except claims.ClaimError as exc:
        flash(request, str(exc))
        return RedirectResponse(f"/support/claims/{claim.id}", status_code=303)
    flash(request, f"Saved. The claim is {STATUSES[claim.status].lower()}.")
    return RedirectResponse(f"/support/claims/{claim.id}", status_code=303)


# ---------------------------------------------------------------- eBay's queue (before /{channel})


@router.post("/ebay/check")
def ebay_check(request: Request, db: Session = Depends(get_db), user: User = Depends(require("support.review"))):
    try:
        manual_sync.request(db, "support_ebay", user)
    except manual_sync.ManualSyncError as exc:
        flash(request, str(exc))
    else:
        flash(request, "Checking eBay: it starts within 15 seconds. Reload this page in a minute.")
    return RedirectResponse("/support/ebay", status_code=303)


def _thread(db: Session, thread_id: int) -> SupportThread:
    thread = db.get(SupportThread, thread_id)
    if thread is None or thread.channel != "ebay":
        raise HTTPException(status_code=404)
    return thread


@router.post("/ebay/threads/{thread_id}/review")
def ebay_review(thread_id: int, request: Request, decision: str = Form(""), note: str = Form(""),
                db: Session = Depends(get_db), user: User = Depends(require("support.review"))):
    thread = _thread(db, thread_id)
    try:
        cases.review(db, thread, decision, note, user)
    except cases.ReviewError as exc:
        flash(request, str(exc))
        return RedirectResponse(f"/support/ebay?tab={_tab_of(thread)}&t={thread.id}", status_code=303)
    if decision == "claim":
        return RedirectResponse("/support/claims/new?" + urlencode(cases.claim_prefill(thread)), status_code=303)
    flash(request, f"{thread.title or thread.source_ref}: {DECISIONS[decision].lower()}.")
    return RedirectResponse(f"/support/ebay?tab={_tab_of(thread)}", status_code=303)


@router.post("/ebay/threads/{thread_id}/send")
def ebay_send(thread_id: int, request: Request, reply: str = Form(""), note: str = Form(""),
              db: Session = Depends(get_db), user: User = Depends(require("support.send"))):
    """Approve and send (Level 1): the reply as shown (edited or not) goes to the buyer on eBay."""
    thread = _thread(db, thread_id)
    back = f"/support/ebay?tab={_tab_of(thread)}&t={thread.id}"
    try:
        sending.send(db, thread, reply, user, note)
    except sending.SendError as exc:
        db.commit()  # a failed send is still recorded
        flash(request, str(exc))
        return RedirectResponse(back, status_code=303)
    db.commit()
    flash(request, "Sent on eBay.")
    return RedirectResponse(back, status_code=303)


@router.post("/autonomy")
async def set_autonomy(request: Request, db: Session = Depends(get_db), user: User = Depends(require("support.autonomy"))):
    """The owner's levels, one per case type (Settings → Support autonomy)."""
    form = await request.form()
    changed = 0
    try:
        for case_type in CASE_TYPES:
            raw = str(form.get(f"level_{case_type}") or "")
            if not raw.isdigit():
                continue
            if sending.level(db, case_type) != int(raw):
                sending.set_level(db, case_type, int(raw), user)
                changed += 1
    except sending.SendError as exc:
        db.rollback()
        flash(request, str(exc))
        return RedirectResponse("/settings#support-autonomy", status_code=303)
    db.commit()
    flash(request, f"Support autonomy saved ({changed} changed)." if changed else "No changes.")
    return RedirectResponse("/settings#support-autonomy", status_code=303)


def autonomy_context(db: Session) -> dict:
    """Settings → Support autonomy: each case type's level and how its sent replies went."""
    from sqlalchemy import func

    from app.support.models import SupportSend

    counts = {(t, edited): n for t, edited, n in db.execute(
        select(SupportSend.case_type, SupportSend.edited, func.count(SupportSend.id))
        .where(SupportSend.outcome == "sent").group_by(SupportSend.case_type, SupportSend.edited))}
    return {"support_levels": sending.levels(db), "support_case_types": CASE_TYPES, "support_level_names": LEVELS,
            "support_max_level": sending.max_level, "support_writes": sending.writes_allowed(),
            "support_sent": {t: (counts.get((t, False), 0), counts.get((t, True), 0)) for t in CASE_TYPES}}


def _tab_of(thread: SupportThread) -> str:
    return {"message": "messages", "notice": "notices"}.get(thread.source, "cases")


# ---------------------------------------------------------------- each channel's customer support


# The inbox's tabs are kinds of conversation, each listing the last 90 days; where each one stands
# is a badge on the row and a filter above the list.
INBOX_TABS = {"cases": "Cases", "messages": "Customer messages", "notices": "eBay notifications"}
INBOX_STATUSES = {
    "cases": {"action": "Action needed", "buyer": "Waiting for buyer", "done": "Done"},
    # Messages: the assistant's priority splits what needs a reply from what needs nothing.
    "messages": {"action": "Needs reply", "fyi": "No action needed", "buyer": "Waiting for buyer", "done": "Done"},
    # eBay's notifications never need a reply: unread or read.
    "notices": {"unread": "Unread", "done": "Read"},
}
INBOX_SORTS = {"urgent": "Most urgent first", "newest": "Newest first", "oldest": "Oldest first"}
INBOX_DAYS = 90


def status_group(thread: SupportThread) -> str:
    """Where a thread stands (a key of its tab's INBOX_STATUSES)."""
    if thread.source == "notice":
        return "unread" if thread.unread and thread.status not in ("done", "rejected") else "done"
    if thread.status == "with_buyer":
        return "buyer"
    if thread.status not in cases.OPEN_THREADS:
        return "done"
    p = thread.proposal
    if thread.source == "message" and p is not None and p.priority == "none" and thread.status == "proposed":
        return "fyi"
    return "action"


def urgent(thread: SupportThread) -> bool:
    p = thread.proposal
    return status_group(thread) == "action" and p is not None and p.priority == "urgent"


TAB_SOURCES = {"cases": cases.KINDS, "messages": ("message",), "notices": ("notice",)}


def _stamp(thread: SupportThread) -> float:
    when = thread.last_message_at or thread.updated_at or thread.created_at or thread.opened_at
    return cases._aware(when).timestamp() if when else 0.0


def recent_threads(db: Session, tab: str = "cases", days: int = INBOX_DAYS, sort: str = "urgent") -> list[SupportThread]:
    """A tab's threads of the last `days` days (opened, a message, or changed since). Most urgent
    first: those needing an answer (urgent ones first), then nothing to do, waiting for the buyer,
    done; cases the soonest to answer first, the rest newest first. Or simply newest or oldest first."""
    since = datetime.now(UTC) - timedelta(days=days)
    sources = TAB_SOURCES[tab]
    rows = list(db.scalars(select(SupportThread).where(
        SupportThread.channel == "ebay", SupportThread.source.in_(sources),
        or_(SupportThread.opened_at >= since, SupportThread.last_message_at >= since, SupportThread.updated_at >= since,
            SupportThread.status.in_(cases.OPEN_THREADS)))))
    if sort == "newest":
        return sorted(rows, key=lambda t: -_stamp(t))
    if sort == "oldest":
        return sorted(rows, key=_stamp)
    order = {key: i for i, key in enumerate(INBOX_STATUSES[tab])}
    if tab == "cases":
        open_ids = {t.id: i for i, t in enumerate(cases.queue(db))}
        rank = lambda t: (order[status_group(t)], open_ids.get(t.id, 0) if status_group(t) != "done" else -_stamp(t))  # noqa: E731
    else:
        rank = lambda t: (order[status_group(t)], not urgent(t), -_stamp(t))  # noqa: E731
    return sorted(rows, key=rank)


SEARCH_CHARS = 20_000  # the most text a conversation is searched in (in the page, for the search as you type)


def search_text(thread: SupportThread) -> str:
    """What the search looks in: the username, subject, SKU, item, references and (messages) the
    text, in lower case and on one line. It's in the page, so the list filters as you type."""
    text = " ".join(filter(None, [thread.buyer, thread.title, thread.sku, thread.item_ref, thread.order_ref,
                                  thread.source_ref, *(m.body for m in thread.messages if thread.source == "message")]))
    return " ".join(text.lower().split())[:SEARCH_CHARS]


def _matches(thread: SupportThread, words: list[str]) -> bool:
    """Search: every word somewhere in search_text (the same test as the page's, as you type)."""
    text = search_text(thread)
    return all(w in text for w in words)


def _inbox(db: Session, tab: str, thread_id: int | None, show: str = "", search: str = "", sort: str = "urgent") -> dict:
    """The eBay inbox: the tab shown, its list (last 90 days, filtered, searched and sorted) and the
    conversation open in the middle."""
    tab = tab if tab in INBOX_TABS else "cases"
    sort = sort if sort in INBOX_SORTS else "urgent"
    statuses = INBOX_STATUSES[tab]
    show = show if show in statuses else ""
    lists = {key: recent_threads(db, key, sort=sort if key == tab else "urgent") for key in INBOX_TABS}
    # The counts: what needs a look (a tab's cases; messages needing a reply; unread notifications).
    counts = {"cases": len(lists["cases"]),
              "messages": sum(status_group(t) == "action" for t in lists["messages"]),
              "notices": sum(status_group(t) == "unread" for t in lists["notices"])}
    rows = lists[tab]
    by_status = {key: sum(status_group(t) == key for t in rows) for key in statuses}
    if show:
        rows = [t for t in rows if status_group(t) == show]
    # The search hides rows rather than leaving them out, so typing in the page brings them back.
    words = search.lower().split()
    hits = {t.id for t in rows if _matches(t, words)} if words else None
    selected = db.get(SupportThread, thread_id) if thread_id else None
    if selected is not None and (selected.channel != "ebay" or selected.source not in TAB_SOURCES[tab]):
        selected = None
    if selected is None and rows:
        selected = next((t for t in rows if hits is None or t.id in hits), None)
    # The order's state from the eBay sync (e.g. sent), for the Tracking box.
    order_status = None
    if selected is not None and selected.order_ref:
        from app.ebay_models import EbayOrder
        order_status = db.scalar(select(EbayOrder.status).where(EbayOrder.order_id == selected.order_ref).limit(1))
    # A suggestion made before the facts changed (e.g. the tracking found since): shown as out of date.
    stale = bool(selected and selected.proposal and selected.facts_hash and selected.facts_hash != cases.facts_hash(selected))
    return {"tabs": INBOX_TABS, "tab": tab, "counts": counts, "statuses": statuses, "by_status": by_status, "days": INBOX_DAYS,
            "show": show, "search": search, "sort": sort, "sorts": INBOX_SORTS,
            "rows": rows, "hits": hits, "search_text": search_text, "selected": selected, "stale": stale, "order_status": order_status, "group_of": status_group, "urgent": urgent}


@router.post("/ebay/threads/{thread_id}/follow-up")
def ebay_follow_up(thread_id: int, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require("support.review"))):
    """Ask the assistant whether to follow up where we wrote last (one call, in the monthly cap)."""
    thread = _thread(db, thread_id)
    try:
        cases.follow_up(db, thread, local_today())
        db.commit()
        flash(request, "The assistant's suggestion is on the right.")
    except (ai.Unavailable, cases.ReviewError) as exc:
        db.commit()  # the failed call is still recorded (cost)
        flash(request, str(exc))
    return RedirectResponse(f"/support/ebay?tab={_tab_of(thread)}&t={thread.id}", status_code=303)


@router.get("/{channel}")
def channel_page(channel: str, request: Request, tab: str = "", t: int | None = None, show: str = "", q: str = "",
                 sort: str = "urgent", db: Session = Depends(get_db)):
    found = channels.BY_KEY.get(channel)
    if found is None:
        raise HTTPException(status_code=404)
    if found.key != "ebay":
        return templates.TemplateResponse(request, "support/coming_later.html", _context(section=found.key, channel=found))
    since = local_today() - timedelta(days=6)
    days = db.scalars(select(DeletionDay).where(DeletionDay.day >= since).order_by(DeletionDay.day.desc())).all()
    inbox = _inbox(db, tab, t, show, q[:100], sort)
    return templates.TemplateResponse(request, "support/ebay.html", _context(
        section="ebay", channel=found, deletion_url=deletion.endpoint_url(),
        deletion_ready=deletion.verification_token() is not None, deletion_days=days,
        deletion_week={name: sum(getattr(d, name) or 0 for d in days) for name in ("received", "verified", "refused", "failed")},
        retention_days=privacy.RETENTION_DAYS, inbox=inbox,
        messages_missing=messages.permission_missing(db), messages_read=_last_check(db, "support_messages"),
        case_types=CASE_TYPES, actions=ACTIONS, thread_statuses=THREAD_STATUSES, decisions=DECISIONS, priorities=PRIORITIES, claim_statuses=STATUSES,
        ai_ready=ai.configured(), ai_model=ai.model(), ai_spent=ai.spent_this_month(db), ai_budget=ai.budget(),
        ai_calls=ai.calls_this_month(db), ai_refused=ai.key_refused(db), last_check=_last_check(db), check_busy=manual_sync.busy(db),
        check_schedule=cases.schedule(), sync_history=manual_sync.history(db, "support_ebay"),
        order_url=lambda ref: channels.order_url("ebay", ref, None), tracking_url=channels.tracking_url,
        **_send_context(db, inbox["selected"])))


def _send_context(db: Session, thread: SupportThread | None) -> dict:
    """Approve and send: whether this conversation's reply can go, and if not why."""
    from app.support.ebay import cases as ebay_cases

    p = thread.proposal if thread is not None else None
    return {"send_refusal": sending.refusal(db, thread) if thread is not None else None,
            "send_level": sending.level(db, p.case_type) if p else 0, "send_writes": sending.writes_allowed(),
            "sendable": thread is not None and thread.source in sending.SENDABLE, "send_modes": SEND_MODES,
            "level_names": LEVELS, "tracking_delivered": ebay_cases.delivered, "tracking_label": ebay_cases.status_label,
            "sent_history": sending.history(db, 20)}


def _last_check(db: Session, job: str = "support_ebay"):
    from app.models import SyncRun

    return db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()).limit(1))
