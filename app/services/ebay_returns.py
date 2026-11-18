"""eBay returns (Returns -> eBay returns): return requests from eBay's Post-Order API (read-only
GET /post-order/v2/return/search) and the charges eBay took for them from the Finances data.

Each return is cut down to a whitelist the moment it arrives (ebay_privacy.strip_return): eBay's
references, the item and quantity, the reason, its state and the refund. The buyer's login name,
name, address and comments are never read into the database or the logs.

Charges deducted: what eBay took from the seller for a returned order on or after the day the
return was opened: postage labels (return labels) and other charges (Finances API transactions
naming that order, SHIPPING_LABEL and NON_SALE_CHARGE), as positive amounts.
"""
import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.ebay_models import EbayFinanceTransaction, EbayListing, EbayVariation, EbayOrder, EbayOrderLine, EbayReturn
from app.services.ebay_privacy import strip_cancellation, strip_case, strip_inquiry, strip_return

PATH = "/post-order/v2/return/search"
INQUIRY_PATH = "/post-order/v2/inquiry/search"  # item not received cases
CASE_PATH = "/post-order/v2/casemanagement/search"  # cases escalated to eBay customer service
CANCEL_PATH = "/post-order/v2/cancellation/search"  # cancelled orders
INITIAL_DAYS = 365  # the first read goes back a year
REREAD_DAYS = 60  # returns change state for weeks: each run reads the last two months again
WINDOW_DAYS = 30
PAGE_SIZE = 200
CHARGE_TYPES = ("SHIPPING_LABEL", "NON_SALE_CHARGE")
PERIODS = {"this_month": "This month", "last_month": "Last month", "30": "Last 30 days", "90": "Last 3 months",
           "180": "Last 6 months"}
REASONS = {
    "ARRIVED_DAMAGED": "Arrived damaged", "DEFECTIVE_ITEM": "Doesn't work / defective", "NOT_AS_DESCRIBED": "Not as described",
    "DIFFERENT_FROM_LISTING": "Not as described", "WRONG_SIZE": "Wrong size", "DOES_NOT_FIT": "Doesn't fit",
    "MISSING_PARTS": "Missing parts or pieces", "ORDERED_WRONG_ITEM": "Ordered the wrong item",
    "ORDERED_ACCIDENTALLY": "Ordered by mistake", "NO_LONGER_NEED_ITEM": "No longer needed",
    "FOUND_BETTER_PRICE": "Found a better price", "WRONG_ITEM": "Wrong item sent", "ARRIVED_LATE": "Arrived too late",
    "EXPIRED_ITEM": "Expired item", "FAKE_OR_COUNTERFEIT": "Not genuine", "OTHER": "Other", "": "Not given",
    "ITEM_NOT_RECEIVED": "Item not received",
    "CANCELLED_BY_SELLER": "Cancelled by you", "CANCELLED_FOR_BUYER": "Cancelled at the buyer's request",
}


def reason_label(code: str | None) -> str:
    code = (code or "").strip()
    return REASONS.get(code.upper(), code.replace("_", " ").capitalize())


def due(db, account, now=None) -> bool:
    """Scheduled once a day."""
    now = now or datetime.now(UTC)
    last = account.returns_synced_at
    if last is None:
        return True
    last = last.replace(tzinfo=UTC) if last.tzinfo is None else last
    return now - last >= timedelta(hours=20)


def _money(amount) -> tuple[Decimal | None, str]:
    if not isinstance(amount, dict):
        return None, ""
    try:
        return Decimal(str(amount.get("value"))), str(amount.get("currency") or "")[:3]
    except (InvalidOperation, TypeError):
        return None, ""


def _when(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _variation(db, account, order_ref: str, item_ref: str):
    """The listing variation the returned line sold: our order line for that order and item."""
    if not order_ref:
        return None
    rows = db.execute(select(EbayOrderLine.variation_id, EbayListing.item_id)
                      .join(EbayOrder, EbayOrder.id == EbayOrderLine.order_id)
                      .outerjoin(EbayVariation, EbayVariation.id == EbayOrderLine.variation_id)
                      .outerjoin(EbayListing, EbayListing.id == EbayVariation.listing_id)
                      .where(EbayOrder.account_id == account.id, EbayOrder.order_id == order_ref)).all()
    matching = [v for v, item in rows if v and (not item_ref or item == item_ref)]
    return matching[0] if matching else (rows[0][0] if len(rows) == 1 else None)


def store(db, account, member: dict) -> bool:
    """One return, stripped first; added or brought up to date. False if it can't be read."""
    kept = strip_return(member)
    ref = kept.get("returnId", "")[:40]
    creation = kept.get("creationInfo") or {}
    opened = _when((creation.get("creationDate") or {}).get("value"))
    if not ref or opened is None:
        return False
    item = creation.get("item") or {}
    row = db.scalar(select(EbayReturn).where(EbayReturn.account_id == account.id, EbayReturn.return_ref == ref))
    if row is None:
        row = EbayReturn(account_id=account.id, return_ref=ref)
    row.order_ref = kept.get("orderId", "")[:100]
    row.item_ref, row.transaction_ref = item.get("itemId", "")[:40], item.get("transactionId", "")[:40]
    try:
        row.quantity = max(1, int(item.get("returnQuantity") or 1))
    except ValueError:
        row.quantity = 1
    row.reason, row.return_type = creation.get("reason", "")[:60], kept.get("currentType", creation.get("type", ""))[:40]
    row.state, row.status, row.opened_at = kept.get("state", "")[:60], kept.get("status", "")[:60], opened
    refund, currency = _money((kept.get("sellerTotalRefund") or {}).get("actualRefundAmount"))
    row.refund_amount, row.currency = refund, currency or "GBP"
    row.variation_id = _variation(db, account, row.order_ref, row.item_ref)
    row.synced_at = datetime.now(UTC)
    db.add(row)
    return True


def _inquiry_line(db, account, item_ref: str, transaction_ref: str):
    """(variation, order ref) an item not received case is about: our order line whose line ID is
    the case's transaction ID (the order then known), else the listing's only variation."""
    rows = db.execute(select(EbayOrderLine.variation_id, EbayOrderLine.line_id, EbayOrder.order_id)
                      .join(EbayOrder, EbayOrder.id == EbayOrderLine.order_id)
                      .join(EbayVariation, EbayVariation.id == EbayOrderLine.variation_id)
                      .join(EbayListing, EbayListing.id == EbayVariation.listing_id)
                      .where(EbayOrder.account_id == account.id, EbayListing.item_id == item_ref)).all() if item_ref else []
    for variation_id, line_id, order_ref in rows:
        if transaction_ref and line_id == transaction_ref:
            return variation_id, order_ref
    variations = {v for v, _, _ in rows}
    return (variations.pop() if len(variations) == 1 else None), ""


def store_inquiry(db, account, member: dict) -> bool:
    """One item not received case, stripped first (never the buyer); added or brought up to date."""
    kept = strip_inquiry(member)
    inquiry = kept.get("inquiryId", "")
    opened = _when((kept.get("creationDate") or {}).get("value"))
    if not inquiry or opened is None:
        return False
    ref = f"INR-{inquiry}"[:40]
    row = db.scalar(select(EbayReturn).where(EbayReturn.account_id == account.id, EbayReturn.return_ref == ref))
    if row is None:
        row = EbayReturn(account_id=account.id, return_ref=ref)
    row.kind, row.quantity, row.reason, row.return_type = "inquiry", 1, "ITEM_NOT_RECEIVED", "ITEM_NOT_RECEIVED"
    row.item_ref, row.transaction_ref = kept.get("itemId", "")[:40], kept.get("transactionId", "")[:40]
    status = kept.get("inquiryStatusEnum", "")[:60]
    row.state, row.status, row.opened_at = status, status, opened
    claim, currency = _money(kept.get("claimAmount"))
    row.claim_amount, row.currency, row.refund_amount = claim, currency or "GBP", None
    row.variation_id, row.order_ref = _inquiry_line(db, account, row.item_ref, row.transaction_ref)
    row.synced_at = datetime.now(UTC)
    db.add(row)
    return True


def store_case(db, account, member: dict) -> bool:
    """One case escalated to eBay customer service, stripped first. eBay doesn't say what kind: one
    matching a return of ours is that return escalated (left out on the page, already counted); any
    other is an item not received case escalated (eBay's search for those leaves escalated ones out)."""
    kept = strip_case(member)
    case = kept.get("caseId", "")
    opened = _when((kept.get("creationDate") or {}).get("value"))
    if not case or opened is None:
        return False
    ref = f"CASE-{case}"[:40]
    row = db.scalar(select(EbayReturn).where(EbayReturn.account_id == account.id, EbayReturn.return_ref == ref))
    if row is None:
        row = EbayReturn(account_id=account.id, return_ref=ref)
    row.kind, row.quantity, row.reason, row.return_type = "case", 1, "ITEM_NOT_RECEIVED", "ESCALATED"
    row.item_ref, row.transaction_ref = kept.get("itemId", "")[:40], kept.get("transactionId", "")[:40]
    status = kept.get("caseStatusEnum", "")[:60]
    row.state, row.status, row.opened_at = status, status, opened
    claim, currency = _money(kept.get("claimAmount"))
    row.claim_amount, row.currency, row.refund_amount = claim, currency or "GBP", None
    row.variation_id, row.order_ref = _inquiry_line(db, account, row.item_ref, row.transaction_ref)
    row.synced_at = datetime.now(UTC)
    db.add(row)
    return True


def store_cancellation(db, account, member: dict) -> bool:
    """One cancelled (or cancelling) order, stripped first: who asked, why, and the refund (the
    amount asked for, once eBay closed it with a refund)."""
    kept = strip_cancellation(member)
    cancel = kept.get("cancelId", "")
    opened = _when((kept.get("cancelRequestDate") or {}).get("value"))
    if not cancel or opened is None:
        return False
    ref = f"CXL-{cancel}"[:40]
    row = db.scalar(select(EbayReturn).where(EbayReturn.account_id == account.id, EbayReturn.return_ref == ref))
    if row is None:
        row = EbayReturn(account_id=account.id, return_ref=ref)
    why = kept.get("cancelReason", "")
    for_buyer = kept.get("requestorType") == "BUYER" or why == "BUYER_ASKED_CANCEL"
    row.kind, row.quantity = "cancel", 1
    row.reason = "CANCELLED_FOR_BUYER" if for_buyer else "CANCELLED_BY_SELLER"
    row.return_type = why[:40]  # eBay's own reason, e.g. OUT_OF_STOCK_OR_CANNOT_FULFILL
    row.state, row.status, row.opened_at = kept.get("cancelState", "")[:60], kept.get("cancelStatus", "")[:60], opened
    row.order_ref, row.item_ref, row.transaction_ref = kept.get("legacyOrderId", "")[:100], "", ""
    amount, currency = _money(kept.get("requestRefundAmount"))
    row.claim_amount, row.currency = amount, currency or "GBP"
    row.refund_amount = amount if row.status == "CANCEL_CLOSED_WITH_REFUND" else None
    row.variation_id = _variation(db, account, row.order_ref, "")
    row.synced_at = datetime.now(UTC)
    db.add(row)
    return True


def cancellations(client, start: datetime, end: datetime, role: str):
    """Cancellations requested from start to end, by `role` (eBay's search gives the seller's only
    unless asked): paged by entries."""
    fmt = lambda value: value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")  # noqa: E731
    offset = 0
    while True:
        data = client.request("GET", CANCEL_PATH, auth_scheme="IAF",
                              headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "Content-Type": "application/json"},
                              params={"creation_date_range_from": fmt(start), "creation_date_range_to": fmt(end), "role": role,
                                      "limit": PAGE_SIZE, "offset": offset}).json()
        found = (data.get("cancellations") or []) if isinstance(data, dict) else []
        yield from (c for c in found if isinstance(c, dict))
        offset += len(found)
        if not found or offset >= int((data.get("total") if isinstance(data, dict) else 0) or 0):
            break


def search(client, start: datetime, end: datetime, path: str = PATH, prefix: str = ""):
    """Return requests (or, path INQUIRY_PATH with prefix "inquiry_", item not received cases)
    opened from start to end (paged)."""
    fmt = lambda value: value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")  # noqa: E731
    page = 1
    while True:
        data = client.request("GET", path, auth_scheme="IAF",
                              headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "Content-Type": "application/json"},
                              params={f"{prefix}creation_date_range_from": fmt(start), f"{prefix}creation_date_range_to": fmt(end),
                                      "limit": PAGE_SIZE, "offset": page}).json()
        members = (data.get("members") or []) if isinstance(data, dict) else []
        yield from (m for m in members if isinstance(m, dict))
        pages = int((data.get("paginationOutput") or {}).get("totalPages") or 1) if isinstance(data, dict) else 1
        if not members or page >= pages:
            break
        page += 1


def sync(db, account, client, run, summary) -> None:
    """Returns opened since the last read (a year back the first time; the last two months
    again each time, as they change state), in 30-day windows, resuming from the checkpoint."""
    now = datetime.now(UTC)
    last = account.returns_synced_at
    last = last.replace(tzinfo=UTC) if last is not None and last.tzinfo is None else last
    start = (last - timedelta(days=REREAD_DAYS)) if last else now - timedelta(days=INITIAL_DAYS)
    if run.checkpoint:
        start = max(start, datetime.fromisoformat(run.checkpoint))
    summary.setdefault("returns", 0)
    skipped: set[str] = set()
    while start < now:
        end = min(start + timedelta(days=WINDOW_DAYS), now)
        for member in search(client, start, end):
            if store(db, account, member):
                summary["returns"] += 1
                run.records += 1
        # Item not received cases, escalated cases and cancellations: a refusal of one doesn't
        # stop the returns or the others (noted in the run).
        from app.services.ebay import EbayError
        for name, label, fetch, keep in [
            ("inquiries", "item not received cases", lambda: search(client, start, end, INQUIRY_PATH, "inquiry_"), store_inquiry),
            ("cases", "escalated cases", lambda: search(client, start, end, CASE_PATH, "case_"), store_case),
            ("cancellations", "cancellations", lambda: (c for role in ("SELLER", "BUYER") for c in cancellations(client, start, end, role)),
             store_cancellation)]:
            if name in skipped:
                continue
            summary.setdefault(label, 0)
            try:
                for member in fetch():
                    if keep(db, account, member):
                        summary[label] += 1
                        run.records += 1
            except EbayError as exc:
                skipped.add(name)
                summary[f"{label} skipped"] = str(exc)[:200]
        run.checkpoint = end.isoformat()
        run.summary = json.dumps(summary)
        db.commit()
        start = end
    account.returns_synced_at = now


# ---------------------------------------------------------------- the page


def period_range(period: str, today: date) -> tuple[date, date]:
    """(first, last) day, both included."""
    if period == "last_month":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if period in ("30", "90", "180"):
        return today - timedelta(days=int(period) - 1), today
    return today.replace(day=1), today  # this month


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def charges(db, rows: list[EbayReturn]) -> Decimal:
    """What eBay took for these returned orders on or after each return was opened (positive)."""
    opened: dict[tuple[int, str], datetime] = {}
    for r in rows:
        if r.order_ref:
            key = (r.account_id, r.order_ref)
            day = datetime.combine(_utc(r.opened_at).date(), datetime.min.time(), tzinfo=UTC)
            opened[key] = min(opened.get(key, day), day)
    if not opened:
        return Decimal("0")
    total = Decimal("0")
    for account_id, order_ref, when, amount in db.execute(
        select(EbayFinanceTransaction.account_id, EbayFinanceTransaction.order_ref, EbayFinanceTransaction.transaction_date,
               EbayFinanceTransaction.amount)
        .where(EbayFinanceTransaction.order_ref.in_({ref for _, ref in opened}),
               EbayFinanceTransaction.transaction_type.in_(CHARGE_TYPES))
    ):
        start = opened.get((account_id, order_ref))
        if start is not None and _utc(when) >= start:
            total -= Decimal(amount)  # a debit is negative: taken from the seller
    return total


def all_refunds(db, account_ids, start: datetime, end: datetime) -> Decimal:
    """Every refund eBay booked in the period (Finances API REFUND transactions, as Reports ->
    eBay's money summary counts them): with or without a return (cancellations, partial refunds,
    item not received…)."""
    total = Decimal("0")
    for amount, status, currency in db.execute(select(EbayFinanceTransaction.amount, EbayFinanceTransaction.status, EbayFinanceTransaction.currency)
                                               .where(EbayFinanceTransaction.account_id.in_(account_ids),
                                                      EbayFinanceTransaction.transaction_type == "REFUND",
                                                      EbayFinanceTransaction.transaction_date >= start,
                                                      EbayFinanceTransaction.transaction_date < end)):
        if (status or "").upper() != "FAILED" and (currency or "GBP") == "GBP":
            total -= Decimal(amount)  # to the buyer: a debit (negative) to the seller
    return total


def reason_rows(reasons: dict, every_refund: Decimal) -> list[dict]:
    """The Reasons panel: each reason's returns and cases, its refunds and share of them, most
    refunded first; and Other refunds: the rest of eBay's refunds in the period (partial refunds
    given without a case, refunds not tied to one of these)."""
    found = sorted(({"label": k, **v} for k, v in reasons.items()), key=lambda r: (-r["refund"], -r["count"], r["label"]))
    listed = sum((r["refund"] for r in found), Decimal("0"))
    if every_refund - listed > Decimal("0.005"):
        found.append({"label": "Other refunds", "count": None, "units": None, "refund": every_refund - listed, "other": True})
    total = sum((r["refund"] for r in found), Decimal("0"))
    for r in found:
        r["share"] = round(100 * r["refund"] / total) if total else 0
    return found


def page_data(db, today: date, period: str) -> dict:
    from app.models import ProductVariant
    from app.services import ebay
    from app.services.ebay import EbayError

    period = period if period in PERIODS else "this_month"
    first, last = period_range(period, today)
    start = datetime.combine(first, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    try:
        accounts = ebay._accounts(db)
    except EbayError:
        accounts = []
    account_ids = [a.id for a in accounts] or [-1]
    rows = list(db.scalars(select(EbayReturn).where(EbayReturn.account_id.in_(account_ids), EbayReturn.opened_at >= start,
                                                    EbayReturn.opened_at < end)
                           .order_by(EbayReturn.opened_at.desc(), EbayReturn.id.desc())))
    # An escalated case is counted once: not when it's a return of ours escalated, nor when the
    # item not received case it grew from is already here.
    seen = {(r.kind, r.account_id, r.item_ref, r.transaction_ref) for r in db.scalars(
        select(EbayReturn).where(EbayReturn.account_id.in_(account_ids), EbayReturn.kind.in_(("return", "inquiry"))))}
    rows = [r for r in rows if r.kind != "case" or not any(
        (kind, r.account_id, r.item_ref, r.transaction_ref) in seen for kind in ("return", "inquiry"))]
    links = ebay.product_links(db, accounts)[0] if accounts else {}
    products = {p.id: p for p in db.scalars(select(ProductVariant).where(
        ProductVariant.id.in_({links[r.variation_id] for r in rows if r.variation_id in links} or {-1})))}
    variations = {v.id: v for v in db.scalars(select(EbayVariation).where(
        EbayVariation.id.in_({r.variation_id for r in rows if r.variation_id} or {-1})))}

    def item_of(r):
        product = products.get(links.get(r.variation_id))
        variation = variations.get(r.variation_id)
        if product:
            return {"key": f"p{product.id}", "label": product.master_sku, "name": product.name, "product": product}
        if variation and variation.sku:
            return {"key": f"s{variation.sku}", "label": variation.sku, "name": "Not linked to a master product", "product": None}
        return {"key": f"i{r.item_ref}", "label": f"Item {r.item_ref or '?'}", "name": "Not in the synced sales", "product": None}

    # An item not received case has no refund amount from eBay: the refunds eBay booked on its order.
    order_refunds: dict[tuple[int, str], Decimal] = {}
    case_orders = {r.order_ref for r in rows if r.kind in ("inquiry", "case", "cancel") and r.order_ref}
    if case_orders:
        for account_id, order_ref, amount in db.execute(select(EbayFinanceTransaction.account_id, EbayFinanceTransaction.order_ref,
                                                               EbayFinanceTransaction.amount)
                                                        .where(EbayFinanceTransaction.order_ref.in_(case_orders),
                                                               EbayFinanceTransaction.transaction_type == "REFUND")):
            order_refunds[(account_id, order_ref)] = order_refunds.get((account_id, order_ref), Decimal("0")) - Decimal(amount)
    # Quantities: a return says how many came back; eBay gives none for a cancellation (the whole
    # order: its units, from the synced sales) or a case (its order line's units).
    order_units: dict[tuple[int, str], int] = {}
    line_units: dict[tuple[int, str, str], int] = {}
    wanted = {r.order_ref for r in rows if r.kind != "return" and r.order_ref}
    if wanted:
        for account_id, order_ref, line_ref, quantity in db.execute(
                select(EbayOrder.account_id, EbayOrder.order_id, EbayOrderLine.line_id, EbayOrderLine.quantity)
                .join(EbayOrderLine, EbayOrderLine.order_id == EbayOrder.id).where(EbayOrder.order_id.in_(wanted))):
            order_units[(account_id, order_ref)] = order_units.get((account_id, order_ref), 0) + (quantity or 0)
            line_units[(account_id, order_ref, line_ref)] = quantity or 0

    def quantity_of(r) -> int:
        if r.kind == "cancel":
            return order_units.get((r.account_id, r.order_ref)) or r.quantity
        if r.kind in ("inquiry", "case"):
            return line_units.get((r.account_id, r.order_ref, r.transaction_ref)) or r.quantity
        return r.quantity

    used: set[tuple[int, str]] = set()  # an order's refunds count once (one case or cancellation)

    def refund_of(r):
        if r.kind == "return" or (r.kind == "cancel" and r.refund_amount is not None):
            return r.refund_amount
        if r.kind == "cancel" and r.status != "CANCEL_CLOSED_UNKNOWN_REFUND":
            return None  # rejected, pending or closed without a refund
        key = (r.account_id, r.order_ref)
        if key in used or key not in order_refunds:
            return None
        used.add(key)
        return order_refunds[key]

    listed, grouped = [], {}
    reasons: dict[str, dict] = {}
    for r in rows:
        item, why = item_of(r), reason_label(r.reason)
        refund, quantity = refund_of(r), quantity_of(r)
        listed.append({"row": r, "item": item, "reason": why, "refund": refund, "case": r.kind in ("inquiry", "case"), "quantity": quantity,
                       "kind": r.kind, "detail": reason_label(r.return_type) if r.kind == "cancel" and r.return_type else ""})
        entry = reasons.setdefault(why, {"count": 0, "units": 0, "refund": Decimal("0")})
        entry["count"] += 1
        entry["units"] += quantity
        entry["refund"] += refund or 0
        g = grouped.setdefault(item["key"], {"item": item, "returns": 0, "cases": 0, "cancels": 0, "units": 0, "refund": Decimal("0"),
                                             "reasons": Counter()})
        g["returns" if r.kind == "return" else "cancels" if r.kind == "cancel" else "cases"] += 1
        g["units"] += quantity
        g["refund"] += refund or 0
        g["reasons"][why] += r.quantity
    by_product = sorted(({**g, "reason": g["reasons"].most_common(1)[0][0]} for g in grouped.values()),
                        key=lambda g: (-g["returns"], -g["units"], g["item"]["label"]))
    returns = [r for r in rows if r.kind == "return"]
    every_refund = all_refunds(db, account_ids, start, end)
    units = sum(r.quantity for r in rows)
    synced = [_utc(a.returns_synced_at) for a in accounts if a.returns_synced_at]
    return {
        "period": period, "periods": PERIODS, "first": first, "last": last,
        "opened": len(returns), "units": sum(r.quantity for r in returns),
        "refunds": sum((r.refund_amount or 0 for r in returns), Decimal("0")),
        "charges": charges(db, returns),
        "all_refunds": every_refund,
        "by_product": by_product,
        "reasons": reason_rows(reasons, every_refund),
        "rows": listed,
        "connected": bool(accounts),
        "synced_at": max(synced) if synced else None,
    }
