"""Reports → Amazon → Returns & Quality: which products come back, why, and whether it's the product.

The Returns page lists every return. This report judges each product: its return rate against
its sales and against the period before, the share of returns that point at the product itself
(defective, not as described, poor quality, missing parts) rather than the customer (changed
their mind) or the delivery (damaged in transit, late, never arrived), the condition the units
came back in, and the customers' own words. From the synced returns (amazon_returns) and sales
(daily_sales); nothing new is read from Amazon.
"""
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AmazonReturn, DailySales, ProductVariant, Sku
from app.services.returns import disposition_label, rate, reason_label, since

PERIODS = {30: "30 days", 90: "3 months", 180: "6 months", 365: "1 year"}
MONTHS = 12
HIGH_RATE = 10.0  # % returned: a product above this (with MIN_RETURNS) is flagged
QUALITY_RATE = 5.0  # % returned for a product reason
MIN_RETURNS = 3
COMMENTS_LIMIT = 150

GROUPS = {"quality": "The product", "customer": "The customer", "delivery": "The delivery"}
QUALITY = {"DEFECTIVE", "NOT_AS_DESCRIBED", "QUALITY_UNACCEPTABLE", "MISSING_PARTS", "APPAREL_STYLE", "NOT_COMPATIBLE",
           "PART_NOT_COMPATIBLE", "DAMAGED_ITEM", "WRONG_ITEM", "SWITCHEROO_WRONG_ITEM"}
DELIVERY = {"DAMAGED_BY_CARRIER", "DAMAGED_BY_FC", "NEVER_ARRIVED", "MISSED_ESTIMATED_DELIVERY", "EXTRA_ITEM",
            "UNDELIVERABLE_REFUSED", "UNDELIVERABLE_UNKNOWN", "UNDELIVERABLE_INSUFFICIENT_ADDRESS",
            "UNDELIVERABLE_FAILED_DELIVERY_ATTEMPTS", "UNDELIVERABLE_CARRIER_MISS_SORTED"}
# FBM reasons are the customer's own words: matched loosely.
QUALITY_WORDS = re.compile(r"defect|faulty|broken|not work|doesn.t work|quality|not as described|missing|wrong item|"
                           r"poor|cheap|flimsy|smell|stain|not as pictured|different from", re.I)
DELIVERY_WORDS = re.compile(r"damaged in|arrived damaged|transit|late|never arrived|not arrived|deliver|lost in", re.I)
BAD_CONDITIONS = {"DEFECTIVE", "CUSTOMER_DAMAGED", "CARRIER_DAMAGED", "DISTRIBUTOR_DAMAGED", "EXPIRED"}


def reason_group(reason: str | None) -> str:
    """Who the return points at: the product, the customer or the delivery."""
    raw = (reason or "").strip()
    code = raw.upper().removeprefix("CR-").replace(" ", "_")
    if code in QUALITY:
        return "quality"
    if code in DELIVERY:
        return "delivery"
    if not raw or (raw == raw.upper() and " " not in raw):
        return "customer"  # no reason, or another Amazon code: the customer's choice
    if QUALITY_WORDS.search(raw):
        return "quality"
    if DELIVERY_WORDS.search(raw):
        return "delivery"
    return "customer"


def _returns(db: Session, first: date, last: date, markets) -> list[AmazonReturn]:
    return list(db.scalars(select(AmazonReturn).where(AmazonReturn.marketplace.in_(markets), AmazonReturn.return_date >= first,
                                                      AmazonReturn.return_date <= last)
                           .order_by(AmazonReturn.return_date.desc(), AmazonReturn.id.desc())))


def _sold(db: Session, first: date, last: date, markets) -> dict[int, int]:
    return {sku_id: int(n or 0) for sku_id, n in db.execute(
        select(DailySales.sku_id, func.sum(DailySales.units))
        .where(DailySales.channel == "amazon", DailySales.date >= first, DailySales.date <= last,
               DailySales.marketplace.in_(markets))
        .group_by(DailySales.sku_id))}


def _month_start(day: date, back: int) -> date:
    m = day.year * 12 + day.month - 1 - back
    return date(m // 12, m % 12 + 1, 1)


def page_data(db: Session, today: date, markets: list[str], days: int) -> dict:
    first = since(today, days)
    prev_last = first - timedelta(days=1)
    prev_first = prev_last - timedelta(days=days - 1)
    rows = _returns(db, first, today, markets)
    prev_rows = _returns(db, prev_first, prev_last, markets)
    sold, prev_sold = _sold(db, first, today, markets), _sold(db, prev_first, prev_last, markets)

    total_sold, total_returned = sum(sold.values()), sum(r.quantity for r in rows)
    prev_total_sold, prev_total_returned = sum(prev_sold.values()), sum(r.quantity for r in prev_rows)
    groups = Counter()
    for r in rows:
        groups[reason_group(r.reason)] += r.quantity
    fba_units = sum(r.quantity for r in rows if r.channel == "fba")
    bad_units = sum(r.quantity for r in rows if (r.disposition or "").upper() in BAD_CONDITIONS)
    sellable_units = sum(r.quantity for r in rows if (r.disposition or "").upper() == "SELLABLE")

    # By SKU.
    variants = {v.id: v for v in db.scalars(select(ProductVariant))}
    sku_ids = {r.sku_id for r in rows if r.sku_id} | {k for k, n in sold.items() if n}
    skus = {s.id: s for s in db.scalars(select(Sku).where(Sku.id.in_(sku_ids)))} if sku_ids else {}
    prev_returned: dict = defaultdict(int)
    for r in prev_rows:
        prev_returned[r.sku_id or r.seller_sku] += r.quantity
    grouped: dict = defaultdict(list)
    for r in rows:
        grouped[r.sku_id or r.seller_sku].append(r)
    by_sku = []
    for key, items in grouped.items():
        sku = skus.get(key) if isinstance(key, int) else None
        if sku is not None and sku.is_parent:
            continue
        returned = sum(r.quantity for r in items)
        quality = sum(r.quantity for r in items if reason_group(r.reason) == "quality")
        reasons = Counter()
        for r in items:
            reasons[reason_label(r.reason)] += r.quantity
        n_sold = sold.get(key, 0) if sku else 0
        n_prev_sold = prev_sold.get(key, 0) if sku else 0
        variant = variants.get(sku.master_variant_id) if sku and sku.master_variant_id else None
        item = {
            "seller_sku": sku.seller_sku if sku else items[0].seller_sku, "sku": sku,
            "name": (variant.name if variant else None) or (sku.title if sku else "") or "",
            "sold": n_sold, "returned": returned, "rate": rate(returned, n_sold),
            "prev_rate": rate(prev_returned.get(key, 0), n_prev_sold),
            "quality": quality, "quality_rate": rate(quality, n_sold),
            "bad": sum(r.quantity for r in items if (r.disposition or "").upper() in BAD_CONDITIONS),
            "reason": reasons.most_common(1)[0][0], "comments": sum(1 for r in items if (r.comment or "").strip()),
        }
        item["flags"] = flags(item)
        by_sku.append(item)
    by_sku.sort(key=lambda x: (-len(x["flags"]), -(x["rate"] or 0), -x["returned"], x["seller_sku"]))

    # The last MONTHS months, for the trend.
    start = _month_start(today, MONTHS - 1)
    monthly_returned, monthly_quality = Counter(), Counter()
    for r in _returns(db, start, today, markets):
        month = r.return_date.replace(day=1)
        monthly_returned[month] += r.quantity
        if reason_group(r.reason) == "quality":
            monthly_quality[month] += r.quantity
    monthly_sold = Counter()
    for day, n in db.execute(select(DailySales.date, func.sum(DailySales.units))
                             .where(DailySales.channel == "amazon", DailySales.date >= start, DailySales.date <= today,
                                    DailySales.marketplace.in_(markets)).group_by(DailySales.date)):
        monthly_sold[day.replace(day=1)] += int(n or 0)
    months = []
    for back in range(MONTHS - 1, -1, -1):
        m = _month_start(today, back)
        months.append({"month": m, "sold": monthly_sold[m], "returned": monthly_returned[m],
                       "rate": rate(monthly_returned[m], monthly_sold[m]), "quality_rate": rate(monthly_quality[m], monthly_sold[m])})

    comments = [r for r in rows if (r.comment or "").strip()]
    comments.sort(key=lambda r: (reason_group(r.reason) != "quality", r.seller_sku, -r.return_date.toordinal()))
    conditions = Counter()
    for r in rows:
        conditions[disposition_label(r.disposition)] += r.quantity
    reasons = Counter()
    for r in rows:
        reasons[(reason_label(r.reason), reason_group(r.reason))] += r.quantity

    return {
        "kpis": {
            "sold": total_sold, "returned": total_returned, "rate": rate(total_returned, total_sold),
            "prev_rate": rate(prev_total_returned, prev_total_sold),
            "quality": groups["quality"], "quality_share": round(100 * groups["quality"] / total_returned) if total_returned else None,
            "quality_rate": rate(groups["quality"], total_sold),
            "sellable_share": round(100 * sellable_units / fba_units) if fba_units else None,
            "bad": bad_units, "flagged": sum(1 for x in by_sku if x["flags"]),
        },
        "groups": [{"key": k, "label": GROUPS[k], "units": groups[k],
                    "share": round(100 * groups[k] / total_returned) if total_returned else 0} for k in GROUPS],
        "reasons": [{"label": k[0], "group": k[1], "units": n} for k, n in reasons.most_common()],
        "conditions": [{"label": k, "units": n} for k, n in conditions.most_common()],
        "by_sku": by_sku, "months": months, "comments": comments[:COMMENTS_LIMIT], "comment_count": len(comments),
        "first": first, "prev_first": prev_first, "prev_last": prev_last,
    }


def flags(item: dict) -> list[str]:
    """Why a product needs looking at."""
    out = []
    if item["returned"] >= MIN_RETURNS and item["rate"] is not None and item["rate"] >= HIGH_RATE:
        out.append(f"High return rate ({item['rate']}%)")
    if item["quality"] >= 2 and item["quality_rate"] is not None and item["quality_rate"] >= QUALITY_RATE:
        out.append(f"Product complaints ({item['quality']} returns, {item['quality_rate']}%)")
    if (item["rate"] is not None and item["prev_rate"] is not None and item["returned"] >= MIN_RETURNS
            and item["rate"] >= 2 * item["prev_rate"] and item["rate"] - item["prev_rate"] >= 3):
        out.append(f"Rising (was {item['prev_rate']}%)")
    return out


def csv_rows(data: dict) -> tuple[list[str], list[list]]:
    head = ["SKU", "Product", "Units sold", "Units returned", "Return rate %", "Previous period %", "Product-related returns",
            "Product-related %", "Came back damaged or defective", "Top reason", "Comments", "Flags"]
    return head, [[x["seller_sku"], x["name"], x["sold"], x["returned"], "" if x["rate"] is None else x["rate"],
                   "" if x["prev_rate"] is None else x["prev_rate"], x["quality"],
                   "" if x["quality_rate"] is None else x["quality_rate"], x["bad"], x["reason"], x["comments"],
                   "; ".join(x["flags"])] for x in data["by_sku"]]
