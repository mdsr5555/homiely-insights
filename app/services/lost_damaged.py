"""Reports → Amazon → Lost & Damaged: units Amazon lost or damaged in its warehouses, what it paid
back, and what it still owes (with the time left to claim).

Sources (synced daily by the worker, worker/jobs.py sync_lost_damaged), for each stock marketplace:
- GET_LEDGER_DETAIL_VIEW_DATA, the inventory ledger: only its "Adjustments" lines, each with
  Amazon's reason code (M misplaced, F found, E damaged at Amazon…). The first sync reads 18
  months (what Amazon keeps), later ones the last LOOKBACK_DAYS, replacing that period.
- GET_FBA_REIMBURSEMENTS_DATA: every reimbursement (money or replacement units), with its reason
  and case. Rows are kept under the marketplace of their currency (the unified EU account lists
  both in each report) and saved once.

What is owed: per SKU, units lost or damaged by Amazon, less units found again, less units
Amazon reimbursed for warehouse loss or damage, oldest first. Amazon reimburses most of these by
itself within about 30 days; after that a claim must be opened within 60 days of the loss.
"""
import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.amazon_loss_models import AmazonLedgerAdjustment, AmazonReimbursement
from app.models import ProductVariant, Sku, SyncRun

LEDGER_REPORT = "GET_LEDGER_DETAIL_VIEW_DATA"
REIMBURSEMENTS_REPORT = "GET_FBA_REIMBURSEMENTS_DATA"
JOB = "sync_lost_damaged"
FIRST_DAYS = 540  # the first sync: the 18 months Amazon keeps
LOOKBACK_DAYS = 60  # later syncs
CLAIM_DAYS = 60  # Amazon's window to claim a warehouse loss or damage
AUTO_DAYS = 30  # Amazon usually reimburses by itself within this
PERIODS = {30: "30 days", 90: "3 months", 180: "6 months", 365: "1 year", 540: "18 months"}
LIST_LIMIT = 200

# Amazon's ledger adjustment codes: (plain English, kind). Kinds: "lost" and "damaged" are Amazon's
# doing (it owes a reimbursement), "found" puts lost units back, "not_amazon" isn't Amazon's
# fault (customer, defect, supplier, expiry), "other" moves or corrects stock.
REASONS = {
    "M": ("Misplaced (lost)", "lost"),
    "5": ("Unrecoverable (lost)", "lost"),
    "F": ("Found", "found"),
    "E": ("Damaged at Amazon", "damaged"),
    "Q": ("Damaged at Amazon (other)", "damaged"),
    "6": ("Damaged on the way in", "damaged"),
    "H": ("Damaged by the customer", "not_amazon"),
    "K": ("Defective item", "not_amazon"),
    "U": ("Damaged by the supplier", "not_amazon"),
    "7": ("Expired", "not_amazon"),
    "D": ("Destroyed (disposal)", "other"),
    "O": ("Inventory correction", "other"),
    "N": ("Transferred", "other"),
    "P": ("Made unsellable", "other"),
    "1": ("Software correction", "other"),
    "3": ("Redefined (another SKU)", "other"),
    "4": ("Redefined (another SKU)", "other"),
}
KIND_NAMES = {"lost": "Lost by Amazon", "damaged": "Damaged by Amazon", "found": "Found again",
              "not_amazon": "Not Amazon's fault", "other": "Moves and corrections"}
# Reimbursement reasons in plain English; WAREHOUSE ones pay back the ledger's lost and damaged units.
REIMBURSEMENT_REASONS = {
    "Lost_Warehouse": "Lost at Amazon",
    "Damaged_Warehouse": "Damaged at Amazon",
    "Lost_Inbound": "Lost on the way in",
    "Damaged_Inbound": "Damaged on the way in",
    "Lost_Outbound": "Lost on the way to the customer",
    "CustomerReturn": "Refunded, not returned",
    "CustomerServiceIssue": "Customer service issue",
    "Removal_Order_Lost": "Removal order lost",
    "Removal_Order_Damaged": "Removal order damaged",
    "FeeCorrection": "Fee correction",
    "General_Adjustment": "General adjustment",
    "Reimbursement_Reversal": "Reversed",
}
WAREHOUSE = {"Lost_Warehouse", "Damaged_Warehouse"}
COUNTRY = {"GB": "UK", "UK": "UK", "FR": "FR"}
CURRENCY_MARKETPLACE = {"GBP": "UK", "EUR": "FR"}


def reason_label(code: str) -> str:
    return REASONS.get(code, (f"Code {code}", "other"))[0]


def reason_kind(code: str) -> str:
    return REASONS.get(code, ("", "other"))[1]


def reimbursement_label(reason: str) -> str:
    if reason in REIMBURSEMENT_REASONS:
        return REIMBURSEMENT_REASONS[reason]
    return (reason or "Other").replace("_", " ").capitalize()


# ---------------------------------------------------------------- reading the reports (pure)


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _rows(text: str) -> list[dict[str, str]]:
    text = text.lstrip("﻿")
    first = text.split("\n", 1)[0]
    delimiter = "\t" if "\t" in first else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    return [{_key(k): (v or "").strip() for k, v in row.items() if k} for row in reader]


def _int(value: str | None) -> int:
    try:
        return int(Decimal((value or "0").replace(",", "")))
    except (InvalidOperation, ValueError):
        return 0


def _dec(value: str | None) -> Decimal | None:
    value = (value or "").replace(",", "").strip()
    if not value:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _day(value: str | None) -> date | None:
    """ISO first (with or without a time), then Amazon's other day formats."""
    value = (value or "").strip()
    if not value:
        return None
    if re.match(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value[:10])
    for text in (value, value.split(" ")[0]):
        for fmt in ("%m/%d/%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%b %d, %Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


def parse_ledger(text: str, marketplace: str) -> list[dict]:
    """The ledger's Adjustments lines for this marketplace (lines from another country are left
    for that country's report)."""
    out = []
    for r in _rows(text):
        if _key(r.get("eventtype", "")) != "adjustments":
            continue
        country = COUNTRY.get(r.get("country", "").upper())
        if country and country != marketplace:
            continue
        day = _day(r.get("dateandtime")) or _day(r.get("date"))
        sku = r.get("msku") or r.get("sku") or ""
        quantity = _int(r.get("quantity"))
        if day is None or not sku or not quantity:
            continue
        out.append({"date": day, "seller_sku": sku[:200], "fnsku": r.get("fnsku") or None, "asin": r.get("asin") or None,
                    "quantity": quantity, "reason": (r.get("reason") or "?")[:10],
                    "disposition": (r.get("disposition") or None), "fulfillment_center": r.get("fulfillmentcenter") or None,
                    "reference_id": (r.get("referenceid") or None)})
    return out


def parse_reimbursements(text: str, marketplace: str) -> list[dict]:
    out = []
    for r in _rows(text):
        rid, sku = r.get("reimbursementid", ""), r.get("sku", "")
        day = _day(r.get("approvaldate"))
        if not rid or not sku or day is None:
            continue
        currency = (r.get("currencyunit") or "").upper() or None
        out.append({
            "marketplace": CURRENCY_MARKETPLACE.get(currency or "", marketplace), "approval_date": day,
            "reimbursement_id": rid[:40], "case_id": r.get("caseid") or None, "order_id": r.get("amazonorderid") or None,
            "reason": (r.get("reason") or "Other")[:60], "seller_sku": sku[:200], "fnsku": r.get("fnsku") or None,
            "asin": r.get("asin") or None, "condition": r.get("condition") or None, "currency": currency,
            "amount_per_unit": _dec(r.get("amountperunit")), "amount": _dec(r.get("amounttotal")) or Decimal("0"),
            "quantity_cash": _int(r.get("quantityreimbursedcash")),
            "quantity_inventory": _int(r.get("quantityreimbursedinventory")),
            "original_reimbursement_id": r.get("originalreimbursementid") or None,
        })
    return out


# ---------------------------------------------------------------- saving


def _sku_ids(db: Session) -> tuple[dict[str, int], dict[str, int]]:
    by_sku, by_asin = {}, {}
    for sku_id, seller_sku, asin, parent in db.execute(select(Sku.id, Sku.seller_sku, Sku.asin, Sku.is_parent)):
        by_sku[seller_sku] = sku_id
        if asin and not parent:
            by_asin.setdefault(asin, sku_id)
    return by_sku, by_asin


def has_data(db: Session, marketplace: str) -> bool:
    return db.scalar(select(func.count()).select_from(AmazonLedgerAdjustment)
                     .where(AmazonLedgerAdjustment.marketplace == marketplace)) > 0


def window(db: Session, marketplace: str, today: date) -> tuple[date, date]:
    """The period the next sync reads: 18 months the first time, then the last LOOKBACK_DAYS."""
    return today - timedelta(days=LOOKBACK_DAYS if has_data(db, marketplace) else FIRST_DAYS), today


def store(db: Session, marketplace: str, first: date, last: date, ledger: list[dict], reimbursements: list[dict]) -> int:
    """The ledger lines replace the marketplace's in [first, last]; each reimbursement line is saved once."""
    by_sku, by_asin = _sku_ids(db)

    def sku_id(r):
        return by_sku.get(r["seller_sku"]) or (by_asin.get(r["asin"]) if r.get("asin") else None)

    db.execute(delete(AmazonLedgerAdjustment).where(AmazonLedgerAdjustment.marketplace == marketplace,
                                                    AmazonLedgerAdjustment.date >= first, AmazonLedgerAdjustment.date <= last))
    kept = [r for r in ledger if first <= r["date"] <= last]
    for r in kept:
        db.add(AmazonLedgerAdjustment(marketplace=marketplace, sku_id=sku_id(r), **r))
    seen = set()
    for r in reimbursements:
        key = (r["reimbursement_id"], r["seller_sku"], r["reason"])
        if key in seen:
            continue
        seen.add(key)
        db.execute(delete(AmazonReimbursement).where(AmazonReimbursement.reimbursement_id == key[0],
                                                     AmazonReimbursement.seller_sku == key[1], AmazonReimbursement.reason == key[2]))
        db.add(AmazonReimbursement(sku_id=sku_id(r), **r))
    db.flush()
    return len(kept) + len(seen)


def synced_at(db: Session) -> datetime | None:
    return db.scalar(select(SyncRun.finished_at).where(SyncRun.job == JOB, SyncRun.status == "success")
                     .order_by(SyncRun.id.desc()).limit(1))


# ---------------------------------------------------------------- what's owed


@dataclass
class Claim:
    """A loss or damage (or what's left of it) that Amazon hasn't reimbursed."""
    line: AmazonLedgerAdjustment
    units: int
    deadline: date
    days_left: int
    status: str  # waiting (Amazon may still pay by itself), claim (open a case now), late (window closed)


def _warehouse_reimbursed(reimbursements: list[AmazonReimbursement]) -> dict[str, int]:
    """Units Amazon paid back for warehouse loss or damage, per SKU (reversals taken off)."""
    warehouse_ids = {r.reimbursement_id for r in reimbursements if r.reason in WAREHOUSE}
    units: dict[str, int] = defaultdict(int)
    for r in reimbursements:
        n = r.quantity_cash + r.quantity_inventory
        if r.reason in WAREHOUSE:
            units[r.seller_sku] += n
        elif r.reason == "Reimbursement_Reversal" and r.original_reimbursement_id in warehouse_ids:
            units[r.seller_sku] -= abs(n)
    return units


def claims(lines: list[AmazonLedgerAdjustment], reimbursements: list[AmazonReimbursement], today: date) -> list[Claim]:
    """Per SKU, oldest first: units found again put back lost units, then reimbursed units pay off
    losses and damage. What's left is owed."""
    paid = _warehouse_reimbursed(reimbursements)
    by_sku: dict[str, list[AmazonLedgerAdjustment]] = defaultdict(list)
    found: dict[str, int] = defaultdict(int)
    for line in lines:
        kind = reason_kind(line.reason)
        if kind in ("lost", "damaged") and line.quantity < 0:
            by_sku[line.seller_sku].append(line)
        elif kind == "found" and line.quantity > 0:
            found[line.seller_sku] += line.quantity
    out = []
    for seller_sku, items in by_sku.items():
        items.sort(key=lambda x: (x.date, x.id or 0))
        back_found, back_paid = found[seller_sku], max(paid[seller_sku], 0)
        for line in items:
            units = -line.quantity
            if reason_kind(line.reason) == "lost" and back_found:
                used = min(units, back_found)
                units, back_found = units - used, back_found - used
            if back_paid:
                used = min(units, back_paid)
                units, back_paid = units - used, back_paid - used
            if units <= 0:
                continue
            deadline = line.date + timedelta(days=CLAIM_DAYS)
            age = (today - line.date).days
            status = "late" if today > deadline else "waiting" if age < AUTO_DAYS else "claim"
            out.append(Claim(line, units, deadline, (deadline - today).days, status))
    order = {"claim": 0, "waiting": 1, "late": 2}
    return sorted(out, key=lambda c: (order[c.status], c.deadline, c.line.seller_sku))


# ---------------------------------------------------------------- the page


def _names(db: Session, sku_ids: set[int]) -> dict[int, tuple[Sku, str]]:
    if not sku_ids:
        return {}
    variants = {v.id: v for v in db.scalars(select(ProductVariant))}
    out = {}
    for s in db.scalars(select(Sku).where(Sku.id.in_(sku_ids))):
        variant = variants.get(s.master_variant_id) if s.master_variant_id else None
        out[s.id] = (s, (variant.name if variant else None) or s.title or "")
    return out


def page_data(db: Session, marketplace: str, today: date, days: int) -> dict:
    first = today - timedelta(days=days - 1)
    all_lines = list(db.scalars(select(AmazonLedgerAdjustment).where(AmazonLedgerAdjustment.marketplace == marketplace)))
    all_paid = list(db.scalars(select(AmazonReimbursement).where(AmazonReimbursement.marketplace == marketplace)))
    if not all_lines and not all_paid:
        return {"empty": True, "synced_at": synced_at(db)}
    lines = [x for x in all_lines if x.date >= first]
    paid = sorted((r for r in all_paid if r.approval_date >= first), key=lambda r: (r.approval_date, r.id or 0), reverse=True)
    owed = [c for c in claims(all_lines, all_paid, today) if c.line.date >= first or c.status != "late"]
    names = _names(db, {x.sku_id for x in all_lines + all_paid if x.sku_id})

    # A value for owed units: the SKU's latest reimbursement per unit, in this account's currency.
    per_unit: dict[str, Decimal] = {}
    for r in sorted(all_paid, key=lambda r: r.approval_date):
        if r.amount_per_unit and r.amount_per_unit > 0:
            per_unit[r.seller_sku] = r.amount_per_unit

    units = Counter()
    for x in lines:
        kind = reason_kind(x.reason)
        if kind in ("lost", "damaged", "not_amazon") and x.quantity < 0:
            units[kind] += -x.quantity
        elif kind == "found" and x.quantity > 0:
            units["found"] += x.quantity
    open_claims = [c for c in owed if c.status in ("claim", "waiting")]
    kpis = {
        "lost": units["lost"], "damaged": units["damaged"], "found": units["found"], "not_amazon": units["not_amazon"],
        "reimbursed_units": sum(r.quantity_cash + r.quantity_inventory for r in paid if r.reason in WAREHOUSE),
        "reimbursed_amount": sum((r.amount for r in paid), Decimal("0")),
        "owed_units": sum(c.units for c in open_claims),
        "owed_value": sum((c.units * per_unit[c.line.seller_sku] for c in open_claims if c.line.seller_sku in per_unit), Decimal("0")),
        "claim_now": sum(c.units for c in owed if c.status == "claim"),
        "late_units": sum(c.units for c in owed if c.status == "late"),
    }

    # By SKU, for the period.
    rows: dict[str, dict] = {}

    def row(seller_sku, sku_id):
        if seller_sku not in rows:
            sku, name = names.get(sku_id, (None, "")) if sku_id else (None, "")
            rows[seller_sku] = {"seller_sku": seller_sku, "sku": sku, "name": name, "lost": 0, "damaged": 0, "found": 0,
                                "not_amazon": 0, "reimbursed_units": 0, "reimbursed_amount": Decimal("0"), "owed": 0}
        return rows[seller_sku]

    for x in lines:
        kind = reason_kind(x.reason)
        r = row(x.seller_sku, x.sku_id)
        if kind in ("lost", "damaged", "not_amazon") and x.quantity < 0:
            r[kind] += -x.quantity
        elif kind == "found" and x.quantity > 0:
            r["found"] += x.quantity
    for p in paid:
        r = row(p.seller_sku, p.sku_id)
        if p.reason in WAREHOUSE:
            r["reimbursed_units"] += p.quantity_cash + p.quantity_inventory
        r["reimbursed_amount"] += p.amount
    for c in open_claims:
        row(c.line.seller_sku, c.line.sku_id)["owed"] += c.units
    by_sku = sorted(rows.values(), key=lambda r: (-r["owed"], -(r["lost"] + r["damaged"]), r["seller_sku"]))

    reasons = Counter()
    for x in lines:
        if x.quantity < 0 or reason_kind(x.reason) == "found":
            reasons[(reason_label(x.reason), reason_kind(x.reason))] += abs(x.quantity)
    paid_reasons = defaultdict(lambda: [0, Decimal("0")])
    for p in paid:
        paid_reasons[reimbursement_label(p.reason)][0] += p.quantity_cash + p.quantity_inventory
        paid_reasons[reimbursement_label(p.reason)][1] += p.amount

    return {
        "empty": False, "synced_at": synced_at(db), "first": first, "kpis": kpis, "by_sku": by_sku,
        "claims": owed[:LIST_LIMIT], "all_claims": owed, "per_unit": per_unit, "names": names,
        "reasons": [{"label": k[0], "kind": k[1], "units": n} for k, n in reasons.most_common()],
        "paid_reasons": sorted(({"label": k, "units": v[0], "amount": v[1]} for k, v in paid_reasons.items()),
                               key=lambda x: -x["amount"]),
        "reimbursements": paid[:LIST_LIMIT], "all_reimbursements": paid, "reimbursement_count": len(paid),
    }


def csv_rows(data: dict, kind: str) -> tuple[list[str], list[list]]:
    """The page's tables for download: by SKU, what's owed, or the reimbursements."""
    if kind == "claims":
        head = ["Date", "SKU", "Product", "Reason", "Units owed", "Fulfilment centre", "Reference", "Claim by", "Days left", "Status"]
        names = {"claim": "Claim now", "waiting": "Amazon may still reimburse", "late": "Too late to claim"}
        return head, [[c.line.date.isoformat(), c.line.seller_sku, data["names"].get(c.line.sku_id, (None, ""))[1] if c.line.sku_id else "",
                       reason_label(c.line.reason), c.units, c.line.fulfillment_center or "", c.line.reference_id or "",
                       c.deadline.isoformat(), c.days_left, names[c.status]] for c in data["all_claims"]]
    if kind == "reimbursements":
        head = ["Approved", "SKU", "Reason", "Case ID", "Reimbursement ID", "Units (money)", "Units (replaced)", "Per unit",
                "Amount", "Currency"]
        return head, [[r.approval_date.isoformat(), r.seller_sku, reimbursement_label(r.reason), r.case_id or "", r.reimbursement_id,
                       r.quantity_cash, r.quantity_inventory, r.amount_per_unit if r.amount_per_unit is not None else "", r.amount,
                       r.currency or ""] for r in data["all_reimbursements"]]
    head = ["SKU", "Product", "Lost", "Damaged", "Found", "Not Amazon's fault", "Reimbursed units", "Reimbursed amount", "Owed units"]
    return head, [[r["seller_sku"], r["name"], r["lost"], r["damaged"], r["found"], r["not_amazon"], r["reimbursed_units"],
                   r["reimbursed_amount"], r["owed"]] for r in data["by_sku"]]
