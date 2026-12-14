"""Reports → Amazon → Inventory Health: is the stock at Amazon costing money, and what to do about it.

The Stock tab answers "when to reorder from the supplier" (days left, Order now / soon, the
pipeline). This page answers the other half: stock sitting at Amazon too long (monthly storage,
then the aged-inventory surcharge from 181 days), too much of it (excess), too little of it
(Amazon's low-inventory-level fee under about 4 weeks of supply, even when the storage unit has
plenty), and stock that can't sell (stranded, unfulfillable).

Sources (synced daily by the worker, worker/jobs.py sync_inventory_health):
- GET_FBA_INVENTORY_PLANNING_DATA, Amazon's "Manage Inventory Health" report: per SKU, stock by
  age, units shipped, sell-through, days of supply, excess, Amazon's estimated storage cost and
  aged-inventory surcharge, and its recommended action. Its columns change now and then, so
  they're matched loosely (case, spaces and hyphens ignored) and a missing one is just empty.
- GET_STRANDED_INVENTORY_UI_DATA: stock whose listing has a problem.
Plus the app's own landed costs (stock value), the storage unit's stock and the storage fees
Amazon has charged (Profit & Loss's money).
"""
import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.amazon_finance_models import AmazonFinancialEvent
from app.amazon_health_models import AmazonInventoryHealth, AmazonStranded
from app.models import ProductGroup, ProductVariant, Sku, SyncRun

PLANNING_REPORT = "GET_FBA_INVENTORY_PLANNING_DATA"
STRANDED_REPORT = "GET_STRANDED_INVENTORY_UI_DATA"
JOB = "sync_inventory_health"
KEEP_DAYS = 90
LOW_SUPPLY_DAYS = 28  # Amazon's low-inventory-level fee: under about 4 weeks of supply
SURCHARGE_FROM_DAYS = 181
STORAGE_CATEGORIES = {"storage_fee": "Storage", "aged_inventory_fee": "Aged inventory surcharge",
                      "low_inventory_fee": "Low-inventory-level fee"}
MARKETPLACE_CODES = {"UK": "UK", "GB": "UK", "AMAZON.CO.UK": "UK", "FR": "FR", "AMAZON.FR": "FR"}

# ---------------------------------------------------------------- reading the reports (pure)


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9+]", "", (name or "").lower())


def _rows(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter="\t")
    return [{_key(k): (v or "").strip() for k, v in row.items() if k} for row in reader]


def _int(value: str | None) -> int:
    try:
        return int(Decimal((value or "0").replace(",", "")))
    except (InvalidOperation, ValueError):
        return 0


def _dec(value: str | None) -> Decimal | None:
    text = (value or "").replace(",", "").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _day(value: str | None) -> date | None:
    text = (value or "").strip()
    for size, fmt in ((10, "%Y-%m-%d"), (10, "%d/%m/%Y")):
        try:
            return datetime.strptime(text[:size], fmt).date()
        except ValueError:
            continue
    return None


def _yes(value: str | None) -> bool | None:
    text = (value or "").strip().lower()
    return True if text in ("yes", "y", "true") else False if text in ("no", "n", "false") else None


def _sum(row: dict, prefix: str, kind=_int):
    """The sum of every column starting with `prefix` (the surcharge's age bands, which Amazon
    changes from time to time); None for money when there's none."""
    values = [kind(v) for k, v in row.items() if k.startswith(prefix)]
    values = [v for v in values if v is not None]
    if kind is _dec:
        return sum(values, Decimal(0)) if values else None
    return sum(values)


def parse_planning(text: str, home: str) -> list[dict]:
    """GET_FBA_INVENTORY_PLANNING_DATA: one dict per SKU of `home`'s marketplace (rows for another
    marketplace, which the unified EU account may list too, are left for that marketplace's own
    report). New, used-condition rows are kept as Amazon gives them."""
    found = []
    for row in _rows(text):
        sku = row.get("sku")
        if not sku:
            continue
        market = MARKETPLACE_CODES.get((row.get("marketplace") or "").upper(), home if not row.get("marketplace") else None)
        if market != home:
            continue
        found.append({
            "snapshot_date": _day(row.get("snapshotdate")),
            "seller_sku": sku, "asin": row.get("asin") or None, "fnsku": row.get("fnsku") or None,
            "available": _int(row.get("available")),
            "inbound": _int(row.get("inboundquantity")),
            "reserved": _int(row.get("totalreservedquantity")),
            "unfulfillable": _int(row.get("unfulfillablequantity")),
            "age_0_90": _int(row.get("invage0to90days")),
            "age_91_180": _int(row.get("invage91to180days")),
            # Older bands: 181-270 and 271-365 where given; else the finer 181-330 / 331-365.
            "age_181_270": _int(row.get("invage181to270days")) if "invage181to270days" in row else _int(row.get("invage181to330days")),
            "age_271_365": _int(row.get("invage271to365days")) if "invage271to365days" in row else _int(row.get("invage331to365days")),
            "age_366_plus": _int(row.get("invage365plusdays")) + _int(row.get("invage366to455days")) + _int(row.get("invage456plusdays")),
            "units_t30": _int(row.get("unitsshippedt30")),
            "units_t90": _int(row.get("unitsshippedt90")),
            "sell_through": _dec(row.get("sellthrough")),
            "days_of_supply": _int(row.get("daysofsupply")) if row.get("daysofsupply") else None,
            "weeks_cover_t90": _dec(row.get("weeksofcovert90")),
            "excess": _int(row.get("estimatedexcessquantity")),
            "storage_cost_next_month": _dec(row.get("estimatedstoragecostnextmonth")),
            "ais_units": _sum(row, "quantitytobechargedais"),
            "ais_estimated": _sum(row, "estimatedais", _dec),
            "recommended_action": (row.get("recommendedaction") or None),
            "recommended_removal": _int(row.get("recommendedremovalquantity")),
            "recommended_price": _dec(row.get("recommendedsalesprice")),
            "alert": row.get("alert") or None,
            "health_status": row.get("fbainventorylevelhealthstatus") or None,
            "min_level": _int(row.get("fbaminimuminventorylevel")) if row.get("fbaminimuminventorylevel") else None,
            "low_fee_applied": _yes(row.get("lowinventorylevelfeeappliedincurrentweek")),
            "your_price": _dec(row.get("yourprice")),
            "currency": (row.get("currency") or None),
            "storage_type": row.get("storagetype") or None,
        })
    return found


def parse_stranded(text: str) -> list[dict]:
    """GET_STRANDED_INVENTORY_UI_DATA: each stranded SKU, why, and what Amazon says to do."""
    found = []
    for row in _rows(text):
        if not row.get("sku"):
            continue
        status = " · ".join(s for s in (row.get("statusprimary"), row.get("statussecondary")) if s)
        found.append({
            "seller_sku": row["sku"], "asin": row.get("asin") or None, "date_stranded": _day(row.get("datestranded")),
            "reason": row.get("strandedreason") or row.get("errormessage") or None,
            "primary_action": row.get("primaryaction") or None, "status": status or None,
            "fulfillable": _int(row.get("fulfillableqty")), "unfulfillable": _int(row.get("unfulfillableqty")),
            "reserved": _int(row.get("reservedquantity")),
        })
    return found


# ---------------------------------------------------------------- storing (the worker)


def store(db: Session, marketplace: str, planning: list[dict], stranded: list[dict], today: date, now: datetime) -> int:
    """Save one marketplace's reports: the planning rows under their snapshot day (replacing that
    day's), the stranded list in place of the last one, and drop days older than KEEP_DAYS."""
    skus = dict(db.execute(select(Sku.seller_sku, Sku.id)).all())
    by_sku = {r["seller_sku"]: r for r in planning}  # one row per SKU (the report can repeat one)
    day = next((r["snapshot_date"] for r in by_sku.values() if r["snapshot_date"]), None) or today
    db.execute(delete(AmazonInventoryHealth).where(AmazonInventoryHealth.marketplace == marketplace,
                                                   AmazonInventoryHealth.snapshot_date == day))
    for r in by_sku.values():
        values = {k: v for k, v in r.items() if k != "snapshot_date"}
        db.add(AmazonInventoryHealth(snapshot_date=day, marketplace=marketplace, sku_id=skus.get(r["seller_sku"]), **values))
    db.execute(delete(AmazonStranded).where(AmazonStranded.marketplace == marketplace))
    for r in stranded:
        db.add(AmazonStranded(marketplace=marketplace, read_at=now, sku_id=skus.get(r["seller_sku"]), **r))
    db.execute(delete(AmazonInventoryHealth).where(AmazonInventoryHealth.snapshot_date < today - timedelta(days=KEEP_DAYS)))
    return len(by_sku) + len(stranded)


# ---------------------------------------------------------------- the page


@dataclass
class Item:
    """One Amazon SKU on the page."""
    h: AmazonInventoryHealth
    sku: Sku | None
    name: str
    image: str | None
    group: str
    unit_cost: Decimal | None  # landed, excluding VAT, in £
    storage: int  # units in the storage unit (UK)
    stranded: AmazonStranded | None
    flags: list[str] = field(default_factory=list)
    # Sales of every listing sharing this stock (one barcode, several SKUs): set by page_data.
    pool_t30: int | None = None
    pool_t90: int | None = None

    @property
    def on_hand(self) -> int:
        return self.h.available + self.h.reserved

    @property
    def aged(self) -> int:  # 181 days or more: the surcharge's
        return self.h.age_181_270 + self.h.age_271_365 + self.h.age_366_plus

    @property
    def ageing_at_risk(self) -> int:
        """Units 91-180 days old that won't sell before they reach 181 days at the last 90 days'
        pace (Amazon ships the oldest first, near enough)."""
        return max(0, self.h.age_91_180 - (self.h.units_t90 if self.pool_t90 is None else self.pool_t90))

    @property
    def per_day(self) -> Decimal:
        return Decimal(self.h.units_t30 if self.pool_t30 is None else self.pool_t30) / 30

    @property
    def cover_days(self) -> int | None:
        if self.h.days_of_supply is not None:
            return self.h.days_of_supply
        return int((self.on_hand + self.h.inbound) / self.per_day) if self.per_day else None

    @property
    def cover_with_storage(self) -> int | None:
        return int((self.on_hand + self.h.inbound + self.storage) / self.per_day) if self.per_day else None

    @property
    def low_supply(self) -> bool:
        status = (self.h.health_status or "").lower()
        return bool(self.h.low_fee_applied) or "low" in status or (
            self.per_day > 0 and self.cover_days is not None and self.cover_days < LOW_SUPPLY_DAYS)

    def value(self, units: int) -> Decimal | None:
        return None if self.unit_cost is None else (self.unit_cost * units).quantize(Decimal("0.01"))


@dataclass
class Action:
    kind: str  # aged, low, ageing, stranded, unfulfillable, excess
    item: Item
    text: str
    weight: Decimal  # sorts within its kind: the money (or units) at stake


ACTION_ORDER = ("aged", "low", "ageing", "stranded", "unfulfillable", "excess")
ACTION_NAMES = {"aged": "Aged: being charged", "low": "Low stock at Amazon", "ageing": "Ageing soon", "stranded": "Stranded",
                "unfulfillable": "Unfulfillable", "excess": "Excess"}


def latest_day(db: Session, marketplace: str) -> date | None:
    return db.scalar(select(func.max(AmazonInventoryHealth.snapshot_date)).where(AmazonInventoryHealth.marketplace == marketplace))


def synced_at(db: Session) -> datetime | None:
    return db.scalar(select(SyncRun.finished_at).where(SyncRun.job == JOB, SyncRun.status == "success")
                     .order_by(SyncRun.id.desc()).limit(1))


def _actions(item: Item) -> list[Action]:
    h, found = item.h, []
    if item.aged or h.ais_units:
        money = h.ais_estimated or item.value(item.aged) or Decimal(item.aged)
        found.append(Action("aged", item, f"{item.aged} units are {SURCHARGE_FROM_DAYS}+ days old"
                            + (f"; Amazon expects to charge {h.currency or ''} {h.ais_estimated:,.2f} surcharge" if h.ais_estimated else "")
                            + ". Cut the price, promote it or remove it to the storage unit.", money))
    if item.low_supply:
        if item.storage > 0:
            text = f"About {item.cover_days} days of stock at Amazon; {item.storage} in the storage unit: send some in."
        else:
            text = f"About {item.cover_days} days of stock at Amazon and none in the storage unit: see Stock for reordering."
        if h.low_fee_applied:
            text = "Amazon charged the low-inventory-level fee this week. " + text
        found.append(Action("low", item, text, item.per_day))
    if item.ageing_at_risk:
        found.append(Action("ageing", item, f"{item.ageing_at_risk} units (91–180 days old) won't sell before {SURCHARGE_FROM_DAYS} days "
                            "at the last 90 days' pace. Act now to avoid the surcharge.",
                            item.value(item.ageing_at_risk) or Decimal(item.ageing_at_risk)))
    if item.stranded is not None:
        s = item.stranded
        units = s.fulfillable + s.unfulfillable + s.reserved
        found.append(Action("stranded", item, f"{units} units can't sell: {s.reason or 'listing problem'}"
                            + (f" (Amazon: {s.primary_action})" if s.primary_action else "") + ".",
                            item.value(units) or Decimal(units)))
    if h.unfulfillable:
        found.append(Action("unfulfillable", item, f"{h.unfulfillable} units can't be sold: create a removal or disposal order.",
                            item.value(h.unfulfillable) or Decimal(h.unfulfillable)))
    if h.excess:
        found.append(Action("excess", item, f"Amazon counts {h.excess} units as excess: don't send more"
                            + (f"; it suggests: {h.recommended_action}" if h.recommended_action else "") + ".",
                            item.value(h.excess) or Decimal(h.excess)))
    return found


def page_data(db: Session, marketplace: str, today: date) -> dict:
    from app.services.pnl_costs import PnlCosts
    from app.services.shipments import storage_units
    from app.services.stock import pool_key

    day = latest_day(db, marketplace)
    if day is None:
        return {"day": None}
    rows = list(db.scalars(select(AmazonInventoryHealth).where(AmazonInventoryHealth.marketplace == marketplace,
                                                               AmazonInventoryHealth.snapshot_date == day)))
    sku_ids = [r.sku_id for r in rows if r.sku_id]
    skus = {s.id: s for s in db.scalars(select(Sku).where(Sku.id.in_(sku_ids)))} if sku_ids else {}
    variants = {v.id: v for v in db.scalars(select(ProductVariant))}
    groups = dict(db.execute(select(ProductGroup.id, ProductGroup.name)).all())
    stranded = {s.seller_sku: s for s in db.scalars(select(AmazonStranded).where(AmazonStranded.marketplace == marketplace))}
    storage = storage_units(db, sku_ids) if marketplace == "UK" else {}
    costs = PnlCosts.load(db, marketplace)

    # A stranded SKU with no row of its own in the health report: shown with the stranded figures.
    listed = {r.seller_sku for r in rows}
    for s in stranded.values():
        if s.seller_sku not in listed:
            rows.append(AmazonInventoryHealth(snapshot_date=day, marketplace=marketplace, sku_id=s.sku_id, seller_sku=s.seller_sku,
                                              asin=s.asin, available=s.fulfillable, reserved=s.reserved, unfulfillable=s.unfulfillable,
                                              inbound=0, age_0_90=0, age_91_180=0, age_181_270=0, age_271_365=0, age_366_plus=0,
                                              units_t30=0, units_t90=0, excess=0, ais_units=0, recommended_removal=0))
            if s.sku_id and s.sku_id not in skus:
                found = db.get(Sku, s.sku_id)
                if found is not None:
                    skus[found.id] = found
    items = []
    for r in rows:
        sku = skus.get(r.sku_id) if r.sku_id else None
        if sku is not None and sku.is_parent:
            continue
        variant = variants.get(sku.master_variant_id) if sku and sku.master_variant_id else None
        item = Item(r, sku, (variant.name if variant else None) or (sku.title if sku else "") or "",
                    sku.display_image if sku else None, groups.get(variant.group_id, "") if variant and variant.group_id else "",
                    costs.cost(variant.id, today) if variant else None, storage.get(r.sku_id, 0) if r.sku_id else 0,
                    stranded.get(r.seller_sku))
        if not (item.on_hand or r.inbound or r.unfulfillable or r.units_t90 or item.stranded):
            continue  # nothing at Amazon and nothing sold: not part of its health
        items.append(item)

    # SKUs sharing a barcode share one stock, which Amazon lists under each: the stock (and
    # Amazon's estimates about it) counts once per pool, against the sales of all its listings.
    by_pool: dict[str, list[Item]] = defaultdict(list)
    for item in items:
        by_pool[pool_key(item.h.fnsku, item.h.seller_sku)].append(item)
    stock = []
    for members in by_pool.values():
        t30, t90 = sum(m.h.units_t30 for m in members), sum(m.h.units_t90 for m in members)
        for m in members:
            m.pool_t30, m.pool_t90 = t30, t90
        stock.append(max(members, key=lambda m: (m.h.units_t90, m.on_hand)))  # the busiest listing speaks for it

    # What to do: once per stock (on its busiest listing); the other listings show the same needs.
    actions = [a for item in stock for a in _actions(item)]
    for members in by_pool.values():
        kinds = [a.kind for a in actions if a.item in members]
        for m in members:
            m.flags.extend(kinds)
    actions.sort(key=lambda a: (ACTION_ORDER.index(a.kind), -a.weight, a.item.h.seller_sku))

    def total(get) -> int:
        return sum(get(i) for i in stock)

    def money(get) -> Decimal:
        return sum((get(i) or Decimal(0) for i in stock), Decimal(0))

    on_hand = total(lambda i: i.on_hand)
    shipped_30 = sum(i.h.units_t30 for i in items)
    shipped_90 = sum(i.h.units_t90 for i in items)
    missing_cost = sum(1 for i in stock if i.unit_cost is None and i.on_hand)
    bands = [("0–90 days", lambda i: i.h.age_0_90), ("91–180 days", lambda i: i.h.age_91_180),
             ("181–270 days", lambda i: i.h.age_181_270), ("271–365 days", lambda i: i.h.age_271_365),
             ("Over 365 days", lambda i: i.h.age_366_plus)]
    ages = [(label, total(get), money(lambda i, get=get: i.value(get(i)))) for label, get in bands]
    kpis = {
        "value": money(lambda i: i.value(i.on_hand + i.h.inbound)),
        "on_hand": on_hand, "inbound": total(lambda i: i.h.inbound), "reserved": total(lambda i: i.h.reserved),
        "sell_through": (Decimal(shipped_90) / on_hand).quantize(Decimal("0.01")) if on_hand else None,
        "weeks_cover": (Decimal(on_hand) / (Decimal(shipped_30) / 30 * 7)).quantize(Decimal("0.1")) if shipped_30 else None,
        "ageing_units": total(lambda i: i.h.age_91_180), "ageing_value": money(lambda i: i.value(i.h.age_91_180)),
        "ageing_at_risk": total(lambda i: i.ageing_at_risk),
        "aged_units": total(lambda i: i.aged), "aged_value": money(lambda i: i.value(i.aged)),
        "ais": money(lambda i: i.h.ais_estimated), "storage_next": money(lambda i: i.h.storage_cost_next_month),
        "excess": total(lambda i: i.h.excess), "unfulfillable": total(lambda i: i.h.unfulfillable),
        "stranded_skus": sum(1 for i in items if i.stranded), "stranded_units": sum(
            i.stranded.fulfillable + i.stranded.unfulfillable + i.stranded.reserved for i in stock if i.stranded),
        "low_skus": sum(1 for i in items if i.low_supply), "low_fee_skus": sum(1 for i in items if i.h.low_fee_applied),
        "currency": next((i.h.currency for i in items if i.h.currency), None),
    }
    return {"day": day, "rows": sorted(items, key=lambda i: (-(i.value(i.on_hand) or 0), i.h.seller_sku)),
            "actions": actions, "action_names": ACTION_NAMES, "kpis": kpis, "ages": ages, "missing_cost": missing_cost,
            "storage_fees": storage_fees(db, marketplace, today), "synced_at": synced_at(db)}


def storage_fees(db: Session, marketplace: str, today: date, months: int = 12) -> list[dict]:
    """What Amazon charged for storage, by month posted (in £): storage, the aged-inventory
    surcharge and the low-inventory-level fee, the last `months` months, oldest first."""
    first = date(today.year, today.month, 1)
    for _ in range(months - 1):
        first = (first - timedelta(days=1)).replace(day=1)
    where = [AmazonFinancialEvent.category.in_(tuple(STORAGE_CATEGORIES)), AmazonFinancialEvent.posted_date >= first]
    # Account-level charges carry no marketplace: they're the UK account's.
    where.append(AmazonFinancialEvent.marketplace == marketplace if marketplace != "UK"
                 else (AmazonFinancialEvent.marketplace == "UK") | AmazonFinancialEvent.marketplace.is_(None))
    found: dict[date, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for posted, category, amount in db.execute(select(AmazonFinancialEvent.posted_date, AmazonFinancialEvent.category,
                                                      AmazonFinancialEvent.amount_gbp).where(*where)):
        found[posted.replace(day=1)][category] += -Decimal(amount)
    out, month = [], first
    while month <= today:
        values = found.get(month, {})
        out.append({"month": month, **{c: values.get(c, Decimal(0)) for c in STORAGE_CATEGORIES},
                    "total": sum(values.values(), Decimal(0))})
        month = (month + timedelta(days=32)).replace(day=1)
    return out

