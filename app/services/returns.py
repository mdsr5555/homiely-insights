"""Amazon customer returns: reading the two returns reports, and the figures on the Returns
tab and SKU pages.

Reports (synced daily by the worker for RETURNS_MARKETPLACES, default UK and FR):
- FBA: GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA (return-date, sku, asin, quantity, reason,
  detailed-disposition, status, customer-comments…);
- FBM: GET_FLAT_FILE_RETURNS_DATA_BY_RETURN_DATE (Return request date, Merchant SKU, ASIN,
  Return quantity, Return reason, Return request status…).
Only what was returned is kept: never the buyer's name, address or order number.

Return rate = units returned ÷ units sold in the same period and marketplace (from the synced
sales; a marketplace whose sales aren't synced has no rate).
"""
import csv
import io
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AmazonReturn, DailySales, Sku

FBA_RETURNS_REPORT = "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA"
FBM_RETURNS_REPORT = "GET_FLAT_FILE_RETURNS_DATA_BY_RETURN_DATE"
REPORTS = {"fba": FBA_RETURNS_REPORT, "fbm": FBM_RETURNS_REPORT}

PERIODS = {7: "7 days", 30: "30 days", 90: "3 months", 180: "6 months", 365: "1 year"}
SUMMARY_DAYS = (7, 30, 90)
LIST_LIMIT = 200

# Amazon's FBA reason codes in plain English (others are shown tidied up).
REASONS = {
    "UNWANTED_ITEM": "No longer needed",
    "DEFECTIVE": "Defective / doesn't work",
    "NOT_AS_DESCRIBED": "Not as described",
    "QUALITY_UNACCEPTABLE": "Quality not acceptable",
    "MISSING_PARTS": "Missing parts or accessories",
    "DAMAGED_BY_CARRIER": "Damaged in transit",
    "DAMAGED_BY_FC": "Damaged at Amazon",
    "ORDERED_WRONG_ITEM": "Ordered by mistake",
    "FOUND_BETTER_PRICE": "Found a better price",
    "NEVER_ARRIVED": "Never arrived",
    "MISSED_ESTIMATED_DELIVERY": "Arrived too late",
    "SWITCHEROO": "Wrong item sent back",
    "EXTRA_ITEM": "Extra item",
    "UNAUTHORIZED_PURCHASE": "Unauthorised purchase",
    "APPAREL_TOO_SMALL": "Too small",
    "APPAREL_TOO_LARGE": "Too large",
    "APPAREL_STYLE": "Style not as expected",
    "NO_REASON_GIVEN": "No reason given",
    "UNDELIVERABLE_REFUSED": "Refused delivery",
    "UNDELIVERABLE_UNKNOWN": "Undeliverable",
    "UNDELIVERABLE_INSUFFICIENT_ADDRESS": "Undeliverable (address)",
    "UNDELIVERABLE_FAILED_DELIVERY_ATTEMPTS": "Undeliverable (no one in)",
}
DISPOSITIONS = {
    "SELLABLE": "Sellable",
    "DEFECTIVE": "Defective",
    "CUSTOMER_DAMAGED": "Damaged by customer",
    "CARRIER_DAMAGED": "Damaged by carrier",
    "DISTRIBUTOR_DAMAGED": "Damaged at Amazon",
    "EXPIRED": "Expired",
}


def reason_label(reason: str | None) -> str:
    if not reason or not reason.strip():
        return "No reason given"
    code = reason.strip()
    key = code.upper().removeprefix("CR-").replace(" ", "_")
    if key in REASONS:
        return REASONS[key]
    if code.isupper() or "_" in code:  # another code: "WRONG_SIZE" -> "Wrong size"
        return code.removeprefix("CR-").replace("_", " ").capitalize()
    return code  # FBM reasons are already words


def disposition_label(disposition: str | None) -> str:
    if not disposition:
        return "Not reported (FBM)"
    return DISPOSITIONS.get(disposition.upper(), disposition.replace("_", " ").capitalize())


# ---------------------------------------------------------------- reading the reports (pure)


@dataclass(frozen=True)
class ReturnRow:
    channel: str
    return_date: date
    seller_sku: str
    asin: str | None
    quantity: int
    reason: str | None
    disposition: str | None
    status: str | None
    comment: str | None


def _rows(text: str) -> list[dict[str, str]]:
    """A tab- (or comma-) separated report as dicts with lower-case, trimmed headers."""
    text = (text or "").lstrip("﻿")
    if not text.strip():
        return []
    first = text.splitlines()[0]
    delimiter = "\t" if "\t" in first else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    reader.fieldnames = [(f or "").strip().lower() for f in reader.fieldnames or []]
    return [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]


def _pick(row: dict[str, str], *names: str) -> str:
    for name in names:
        if row.get(name):
            return row[name]
    return ""


DATE_FORMATS = ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d/%m/%Y", "%d.%m.%Y", "%b %d, %Y", "%Y/%m/%d")


def parse_when(value: str, tz: str) -> date | None:
    """Amazon's dates, as the local (UK) day: ISO timestamps (converted from their zone) or
    plain dates in the usual report formats."""
    value = (value or "").strip()
    if not value:
        return None
    iso = value.replace(" UTC", "+00:00").replace(" GMT", "+00:00").replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        moment = None
    if moment is not None:
        if moment.tzinfo is None:
            return moment.date()
        return moment.astimezone(ZoneInfo(tz)).date()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value[:20].strip(), fmt).date()
        except ValueError:
            continue
    return None


def _quantity(value: str) -> int:
    try:
        return max(int(float(value or "1")), 0)
    except ValueError:
        return 1


def parse_fba_returns(text: str, tz: str) -> list[ReturnRow]:
    """GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA. The order id, fulfilment centre and licence
    plate are ignored on purpose."""
    found = []
    for row in _rows(text):
        day = parse_when(_pick(row, "return-date", "return date"), tz)
        sku = _pick(row, "sku", "seller-sku")
        if day is None or not sku:
            continue
        found.append(ReturnRow(
            channel="fba", return_date=day, seller_sku=sku[:100], asin=_pick(row, "asin")[:20] or None,
            quantity=_quantity(_pick(row, "quantity")), reason=_pick(row, "reason")[:200] or None,
            disposition=_pick(row, "detailed-disposition", "disposition")[:40] or None,
            status=_pick(row, "status")[:100] or None, comment=_pick(row, "customer-comments", "customer comments") or None,
        ))
    return found


def parse_fbm_returns(text: str, tz: str) -> list[ReturnRow]:
    """GET_FLAT_FILE_RETURNS_DATA_BY_RETURN_DATE. The order id, buyer, addresses, tracking and
    amounts are ignored on purpose."""
    found = []
    for row in _rows(text):
        day = parse_when(_pick(row, "return request date", "return-request-date", "return date"), tz)
        sku = _pick(row, "merchant sku", "merchant-sku", "sku")
        if day is None or not sku:
            continue
        found.append(ReturnRow(
            channel="fbm", return_date=day, seller_sku=sku[:100], asin=_pick(row, "asin")[:20] or None,
            quantity=_quantity(_pick(row, "return quantity", "return-quantity", "quantity")),
            reason=_pick(row, "return reason", "return-reason", "reason")[:200] or None, disposition=None,
            status=_pick(row, "return request status", "return-request-status", "status")[:100] or None,
            comment=_pick(row, "customer comments", "customer-comments", "buyer comments") or None,
        ))
    return found


PARSERS = {"fba": parse_fba_returns, "fbm": parse_fbm_returns}


def match_skus(session: Session, rows: list[ReturnRow]) -> dict[str, int | None]:
    """Seller SKU -> our SKU id: the same seller SKU, else (one SKU with) the same ASIN."""
    by_sku = {s.seller_sku: s.id for s in session.scalars(select(Sku))}
    by_asin: dict[str, list[int]] = defaultdict(list)
    for sku in session.scalars(select(Sku).where(Sku.asin.is_not(None), Sku.is_parent.is_(False))):
        by_asin[sku.asin].append(sku.id)
    matched = {}
    for row in rows:
        if row.seller_sku in by_sku:
            matched[row.seller_sku] = by_sku[row.seller_sku]
        elif row.asin and len(by_asin.get(row.asin, [])) >= 1:
            matched[row.seller_sku] = sorted(by_asin[row.asin])[0]
        else:
            matched[row.seller_sku] = None
    return matched


# ---------------------------------------------------------------- figures


def since(today: date, days: int) -> date:
    """The first day of "the last N days" (today included)."""
    return today - timedelta(days=days - 1)


def rate(returned: int, sold: int) -> float | None:
    """Return rate in %, or None without sales to compare with."""
    return round(100 * returned / sold, 1) if sold > 0 else None


def _returned(session: Session, first: date, marketplaces, sku_ids=None) -> dict:
    stmt = (select(AmazonReturn.marketplace, func.sum(AmazonReturn.quantity))
            .where(AmazonReturn.return_date >= first, AmazonReturn.marketplace.in_(marketplaces))
            .group_by(AmazonReturn.marketplace))
    if sku_ids is not None:
        stmt = stmt.where(AmazonReturn.sku_id.in_(sku_ids))
    return {m: int(n or 0) for m, n in session.execute(stmt)}


def _sold(session: Session, first: date, last: date, marketplaces, sku_ids=None) -> dict:
    stmt = (select(DailySales.marketplace, func.sum(DailySales.units))
            .where(DailySales.channel == "amazon", DailySales.date >= first, DailySales.date <= last,
                   DailySales.marketplace.in_(marketplaces))
            .group_by(DailySales.marketplace))
    if sku_ids is not None:
        stmt = stmt.where(DailySales.sku_id.in_(sku_ids))
    return {m: int(n or 0) for m, n in session.execute(stmt)}


def summary(session: Session, today: date, marketplaces) -> dict[str, list[dict]]:
    """Per marketplace, for the last 7 / 30 / 90 days: units returned, sold, and the rate."""
    cards = {m: [] for m in marketplaces}
    for days in SUMMARY_DAYS:
        first = since(today, days)
        returned = _returned(session, first, marketplaces)
        sold = _sold(session, first, today, marketplaces)
        for m in marketplaces:
            r, s = returned.get(m, 0), sold.get(m, 0)
            cards[m].append({"days": days, "label": PERIODS[days], "returned": r, "sold": s, "rate": rate(r, s)})
    return cards


def _filtered(session: Session, today: date, days: int, marketplaces, sku_text: str = "", reason: str = ""):
    stmt = select(AmazonReturn).where(AmazonReturn.return_date >= since(today, days),
                                      AmazonReturn.marketplace.in_(marketplaces))
    if sku_text.strip():
        like = sku_text.strip()
        stmt = stmt.where(AmazonReturn.seller_sku.icontains(like, autoescape=True)
                          | AmazonReturn.asin.icontains(like, autoescape=True))
    rows = list(session.scalars(stmt.order_by(AmazonReturn.return_date.desc(), AmazonReturn.id.desc())))
    if reason:
        rows = [r for r in rows if reason_label(r.reason) == reason]
    return rows


def top_skus(session: Session, today: date, days: int, marketplaces, limit: int = 10) -> list[dict]:
    """The most returned SKUs in the period: units returned, return rate, most common reason."""
    rows = _filtered(session, today, days, marketplaces)
    grouped: dict[str, list[AmazonReturn]] = defaultdict(list)
    for r in rows:
        grouped[r.seller_sku].append(r)
    first = since(today, days)
    sku_ids = {r.sku_id for r in rows if r.sku_id}
    sold_by_sku: dict[int, int] = {}
    if sku_ids:
        for sku_id, units in session.execute(
            select(DailySales.sku_id, func.sum(DailySales.units))
            .where(DailySales.channel == "amazon", DailySales.date >= first, DailySales.date <= today,
                   DailySales.marketplace.in_(marketplaces), DailySales.sku_id.in_(sku_ids))
            .group_by(DailySales.sku_id)
        ):
            sold_by_sku[sku_id] = int(units or 0)
    found = []
    for seller_sku, items in grouped.items():
        returned = sum(r.quantity for r in items)
        reasons = Counter()
        for r in items:
            reasons[reason_label(r.reason)] += r.quantity
        sku = next((r.sku for r in items if r.sku is not None), None)
        found.append({
            "seller_sku": seller_sku, "sku": sku, "returned": returned,
            "rate": rate(returned, sold_by_sku.get(sku.id, 0)) if sku else None,
            "reason": reasons.most_common(1)[0][0],
        })
    return sorted(found, key=lambda x: (-x["returned"], x["seller_sku"]))[:limit]


def breakdown(rows: list[AmazonReturn], label) -> list[dict]:
    """Units per label (reason or disposition), biggest first, with each one's share in %."""
    counts = Counter()
    for r in rows:
        counts[label(r)] += r.quantity
    total = sum(counts.values()) or 1
    return [{"label": k, "units": v, "share": round(100 * v / total)} for k, v in counts.most_common()]


def page_data(session: Session, today: date, marketplaces, market: str = "", days: int = 30,
              sku_text: str = "", reason: str = "") -> dict:
    chosen = [market] if market in marketplaces else list(marketplaces)
    rows = _filtered(session, today, days, chosen, sku_text, reason)
    all_in_period = _filtered(session, today, days, chosen)
    return {
        "summary": summary(session, today, marketplaces),
        "top": top_skus(session, today, days, chosen),
        "reasons": breakdown(all_in_period, lambda r: reason_label(r.reason)),
        "dispositions": breakdown(all_in_period, lambda r: disposition_label(r.disposition)),
        "rows": rows[:LIST_LIMIT],
        "total_rows": len(rows),
        "reason_choices": sorted({reason_label(r.reason) for r in all_in_period}),
    }


def for_sku(session: Session, sku: Sku, today: date, marketplaces, days: int = 90, recent: int = 10) -> dict:
    """The SKU page's Returns section: its return rate (last `days`) and its latest returns."""
    first = since(today, days)
    returned = sum(_returned(session, first, marketplaces, [sku.id]).values())
    sold = sum(_sold(session, first, today, marketplaces, [sku.id]).values())
    latest = list(session.scalars(
        select(AmazonReturn).where(AmazonReturn.sku_id == sku.id)
        .order_by(AmazonReturn.return_date.desc(), AmazonReturn.id.desc()).limit(recent)
    ))
    return {"days": days, "returned": returned, "sold": sold, "rate": rate(returned, sold), "latest": latest}


def synced_at(session: Session) -> datetime | None:
    value = session.scalar(select(func.max(AmazonReturn.synced_at)))
    if value is not None and value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value
