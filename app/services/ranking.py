"""Reports → Amazon reports → Ranking: each product's Amazon Best Sellers Rank, with its history.

- What's read: the Catalog Items API's salesRanks for every ASIN Homiely sells in the marketplace
  (its active Amazon listings, and anything sold in the last 90 days), 20 per request, by the daily
  sync_rankings job. Amazon gives a rank in the main category ("#1,234 in Home & Kitchen") and in each
  sub-category ("#12 in Bread Proofing Baskets"), each with a link to that best-sellers list.
- Amazon gives only today's rank, so every day's reading is kept (amazon_ranks) and the history
  columns (10 days ago … 1 year ago) fill in as days pass.
- The highlighted rank is the product's best sub-category rank; its history is that same
  sub-category's.
- "Why it moved": hints from what the app already has, comparing the last HINT_DAYS days with the
  HINT_DAYS before: stock at Amazon, Sponsored Products spend, average price and units sold.

No buyer data: Amazon's public ranks and Homiely's own figures only.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.amazon_rank_models import AmazonRank
from app.models import DailySales, InventorySnapshot, MarketplaceListing, Sku, SyncRun

JOB = "sync_rankings"
SOLD_DAYS = 90  # besides active listings: anything sold in the last 90 days is ranked too
# The history columns: label, days back. A reading up to `days // 10` (at least 3) days older still counts.
HISTORY = (("10D", 10), ("20D", 20), ("1M", 30), ("3M", 91), ("6M", 182), ("1Y", 365))
TREND_DAYS = 30  # the small trend line
HINT_DAYS = 10  # "why it moved": the last 10 days against the 10 before
MOVED_RATIO = Decimal("1.2")  # a rank 20% better or worse (and 5+ places) has moved
MOVED_PLACES = 5
AD_CHANGE, PRICE_CHANGE, SALES_CHANGE = 30, 5, 25  # % changes worth a hint
AD_MIN, SALES_MIN = Decimal("5"), 5  # ...when there was at least £5 of ad spend / 5 units before
TOP = (10, 100)  # the cards: products in the top 10 / top 100 of their sub-category
INACTIVE = ("inactive", "incomplete", "closed", "deleted", "suppressed")
CENTS = Decimal("0.01")


# ---------------------------------------------------------------- reading and storing


def asins_to_rank(db: Session, marketplace: str, today: date) -> list[str]:
    """Every child ASIN Homiely sells in the marketplace: its active Amazon listings, and anything sold
    in the last SOLD_DAYS days."""
    parents = set(db.scalars(select(Sku.asin).where(Sku.is_parent.is_(True), Sku.asin.is_not(None))))
    found = {a for a, status in db.execute(select(MarketplaceListing.listing_identifier, MarketplaceListing.listing_status).where(
        MarketplaceListing.provider == "amazon", MarketplaceListing.region == marketplace,
        MarketplaceListing.listing_identifier.is_not(None))) if a and (status or "").strip().lower() not in INACTIVE}
    found |= set(db.scalars(select(Sku.asin).distinct().join(DailySales, DailySales.sku_id == Sku.id).where(
        DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.units > 0,
        DailySales.date >= today - timedelta(days=SOLD_DAYS), Sku.is_parent.is_(False), Sku.asin.is_not(None))))
    return sorted(a.strip().upper() for a in found if a and a.strip() and a not in parents)


def parse_ranks(items: list[dict], marketplace_id: str) -> list[dict]:
    """searchCatalogItems items (includedData=salesRanks) -> one dict per ASIN and category: the main
    category (displayGroupRanks) and each sub-category (classificationRanks), for this marketplace."""
    out = []
    for item in items or []:
        asin = (item.get("asin") or "").strip().upper()
        if not asin:
            continue
        for ranks in item.get("salesRanks") or []:
            if ranks.get("marketplaceId") not in (None, marketplace_id):
                continue
            for main, key, entries in ((False, "classificationId", ranks.get("classificationRanks")),
                                       (True, "websiteDisplayGroup", ranks.get("displayGroupRanks"))):
                for entry in entries or []:
                    try:
                        rank = int(entry.get("rank"))
                    except (TypeError, ValueError):
                        continue
                    title = (entry.get("title") or "").strip()
                    category_id = str(entry.get(key) or title).strip()
                    if not category_id or rank <= 0:
                        continue
                    out.append({"asin": asin, "main": main, "category_id": category_id[:100], "category": (title or category_id)[:300],
                                "link": (entry.get("link") or None) and entry["link"][:500], "rank": rank})
    return out


def store(db: Session, marketplace: str, rows: list[dict], today: date, now: datetime) -> int:
    """Today's ranks replace any read earlier today (a second Sync now the same day)."""
    db.execute(delete(AmazonRank).where(AmazonRank.marketplace == marketplace, AmazonRank.snapshot_date == today))
    seen = set()
    for row in rows:
        key = (row["asin"], row["category_id"])
        if key in seen:
            continue
        seen.add(key)
        db.add(AmazonRank(snapshot_date=today, marketplace=marketplace, read_at=now, **row))
    db.flush()
    return len(seen)


def synced(db: Session) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.job == JOB).order_by(SyncRun.id.desc()).limit(1))


# ---------------------------------------------------------------- the page


@dataclass
class Hint:
    text: str
    tone: str  # "bad", "good" or "info"


@dataclass
class Product:
    asin: str
    sub: AmazonRank | None  # the highlighted rank: the best sub-category rank (else the main one)
    main: AmazonRank | None
    others: list = field(default_factory=list)  # other sub-categories it's ranked in
    history: dict = field(default_factory=dict)  # "10D" -> rank then (same category), or None
    trend: list = field(default_factory=list)  # [(day, rank)] for TREND_DAYS
    sku: str | None = None
    sku_id: int | None = None
    title: str = ""
    image: str | None = None
    units_7d: int = 0
    hints: list = field(default_factory=list)
    best: int | None = None  # the best rank recorded in that category
    family_key: str = ""  # its product family: the catalogue's master product, else Amazon's parent listing
    family_name: str = ""

    @property
    def rank(self) -> int | None:
        return self.sub.rank if self.sub else None

    def change(self, label: str) -> int | None:
        """Places gained since then (positive: better now)."""
        then = self.history.get(label)
        return then - self.rank if then is not None and self.rank is not None else None

    @property
    def moved(self) -> str | None:
        """"up" / "down" against 10 days ago, if it moved enough to matter."""
        then = self.history.get("10D")
        if then is None or self.rank is None:
            return None
        if self.rank * MOVED_RATIO <= then and then - self.rank >= MOVED_PLACES:
            return "up"
        if then * MOVED_RATIO <= self.rank and self.rank - then >= MOVED_PLACES:
            return "down"
        return None

    @property
    def trend_points(self) -> str:
        """The trend as SVG polyline points in a 100 x 24 box, a better rank higher up."""
        if len(self.trend) < 2:
            return ""
        first = self.trend[0][0]
        days = max((self.trend[-1][0] - first).days, 1)
        ranks = [r for _, r in self.trend]
        low, high = min(ranks), max(ranks)
        spread = max(high - low, 1)
        return " ".join(f"{(d - first).days / days * 100:.1f},{2 + (r - low) / spread * 20:.1f}" for d, r in self.trend)


def _order(p) -> tuple:
    return (p.rank is None, p.rank or 0, p.asin)


class Family:
    """A product family on the page: its variations (each its own ASIN), shown as one row with the
    best-ranked variation's rank and history (variations usually share the family's rank), the units
    of all of them, and the variations underneath (collapsed)."""

    def __init__(self, name: str, members: list[Product]):
        self.members = sorted(members, key=_order)
        self.lead = self.members[0]
        self.name = name or self.lead.title or self.lead.sku or self.lead.asin

    def __getattr__(self, attr):  # rank, sub, main, others, history, change, moved, trend, best, image, hints...
        return getattr(self.lead, attr)

    @property
    def units_7d(self) -> int:
        return sum(m.units_7d for m in self.members)

    @property
    def search_text(self) -> str:
        return " ".join([self.name] + [f"{m.sku or ''} {m.asin} {m.title}" for m in self.members]).lower()


def group(products) -> list[Family]:
    """Products by family (the catalogue's master product, else Amazon's parent listing), best rank first."""
    by_key: dict[str, list[Product]] = defaultdict(list)
    for p in products:
        by_key[p.family_key or p.asin].append(p)
    families = [Family(next((m.family_name for m in members if m.family_name), ""), members) for members in by_key.values()]
    return sorted(families, key=lambda f: _order(f.lead))


def _percent(new, old) -> int | None:
    return int(round((Decimal(new) - Decimal(old)) / Decimal(old) * 100)) if old else None


def _hints(db: Session, marketplace: str, today: date, products: dict[str, Product], skus_by_asin: dict[str, list[Sku]],
           symbol: str = "£") -> None:
    recent_start, before_start = today - timedelta(days=HINT_DAYS - 1), today - timedelta(days=2 * HINT_DAYS - 1)
    sku_asin = {s.id: a for a, skus in skus_by_asin.items() for s in skus}

    # Units and sales (for the average price), each window.
    sold = defaultdict(lambda: {"recent": [0, Decimal(0)], "before": [0, Decimal(0)]})
    for sku_id, day, units, revenue in db.execute(select(DailySales.sku_id, DailySales.date, DailySales.units, DailySales.revenue).where(
            DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.sku_id.in_(list(sku_asin) or [0]),
            DailySales.date >= before_start, DailySales.date <= today)):
        window = sold[sku_asin[sku_id]]["recent" if day >= recent_start else "before"]
        window[0] += units or 0
        window[1] += Decimal(revenue or 0)

    # Sponsored Products spend, each window.
    spend = defaultdict(lambda: {"recent": Decimal(0), "before": Decimal(0)})
    try:
        from app.amazon_ads_models import AmazonAdsDaily, AmazonAdsProfile
        for asin, day, cost in db.execute(select(AmazonAdsDaily.asin, AmazonAdsDaily.date, AmazonAdsDaily.cost)
                                          .join(AmazonAdsProfile, AmazonAdsProfile.id == AmazonAdsDaily.profile_id).where(
                AmazonAdsProfile.marketplace == marketplace, AmazonAdsDaily.ad_product == "SP",
                AmazonAdsDaily.date >= before_start, AmazonAdsDaily.date <= today)):
            if asin:
                spend[asin.upper()]["recent" if day >= recent_start else "before"] += Decimal(cost or 0)
    except Exception:  # Amazon Ads isn't set up: no ad hints
        pass

    # Stock at Amazon: every snapshot of the ASIN's SKUs in the last HINT_DAYS days, totalled per read.
    stock = defaultdict(lambda: defaultdict(int))
    for sku_id, captured, fulfillable in db.execute(select(InventorySnapshot.sku_id, InventorySnapshot.captured_at,
                                                           InventorySnapshot.fulfillable).where(
            InventorySnapshot.marketplace == marketplace, InventorySnapshot.sku_id.in_(list(sku_asin) or [0]),
            InventorySnapshot.captured_at >= datetime.combine(recent_start, datetime.min.time()))):
        stock[sku_asin[sku_id]][captured] += fulfillable or 0

    for asin, p in products.items():
        reads = stock.get(asin)
        if reads:
            latest = reads[max(reads)]
            if latest == 0:
                p.hints.append(Hint("Out of stock at Amazon now", "bad"))
            elif min(reads.values()) == 0:
                p.hints.append(Hint(f"Ran out of stock at Amazon in the last {HINT_DAYS} days", "bad"))
        s = spend.get(asin)
        if s and s["before"] >= AD_MIN:
            change = _percent(s["recent"], s["before"])
            if change is not None and abs(change) >= AD_CHANGE:
                p.hints.append(Hint(f"Ad spend {'up' if change > 0 else 'down'} {abs(change)}% "
                                    f"({symbol}{s['before'].quantize(CENTS)} → {symbol}{s['recent'].quantize(CENTS)})", _tone(p, "good" if change > 0 else "bad")))
        w = sold.get(asin)
        if w:
            (units_now, money_now), (units_then, money_then) = w["recent"], w["before"]
            if units_now and units_then:
                price_now, price_then = money_now / units_now, money_then / units_then
                change = _percent(price_now, price_then)
                if change is not None and abs(change) >= PRICE_CHANGE:
                    p.hints.append(Hint(f"Average price {'up' if change > 0 else 'down'} {abs(change)}% "
                                        f"({symbol}{price_then.quantize(CENTS)} → {symbol}{price_now.quantize(CENTS)})", _tone(p, "bad" if change > 0 else "good")))
            if units_then >= SALES_MIN:
                change = _percent(units_now, units_then)
                if change is not None and abs(change) >= SALES_CHANGE:
                    p.hints.append(Hint(f"Units sold {'up' if change > 0 else 'down'} {abs(change)}% ({units_then} → {units_now})",
                                        _tone(p, "good" if change > 0 else "bad")))


def _tone(p: Product, effect: str) -> str:
    """A change's colour: red ("bad") only when the rank is falling and the change could explain it
    (ad spend down, price up, units down), green when it's climbing and the change could explain
    that; otherwise just information (less ad spend isn't bad in itself). Out of stock is always red."""
    if (effect == "bad" and p.moved == "down") or (effect == "good" and p.moved == "up"):
        return effect
    return "info"


def _rank_on(by_day: dict[date, int], target: date, days: int) -> int | None:
    """The rank read on `target`, else on the latest day up to max(3, days // 10) days before it."""
    for back in range(max(3, days // 10) + 1):
        rank = by_day.get(target - timedelta(days=back))
        if rank is not None:
            return rank
    return None


def page_data(db: Session, marketplace: str, today: date, symbol: str = "£") -> dict:
    run = synced(db)
    latest = db.scalar(select(func.max(AmazonRank.snapshot_date)).where(AmazonRank.marketplace == marketplace))
    if latest is None:
        return {"products": [], "run": run, "latest": None}
    products: dict[str, Product] = {}
    for r in db.scalars(select(AmazonRank).where(AmazonRank.marketplace == marketplace, AmazonRank.snapshot_date == latest)):
        p = products.setdefault(r.asin, Product(r.asin, None, None))
        if r.main:
            p.main = r
        else:
            p.others.append(r)
    for p in products.values():
        p.others.sort(key=lambda r: r.rank)
        if p.others:
            p.sub = p.others.pop(0)
        else:
            p.sub = p.main  # no sub-category rank: the main one is highlighted

    # Each highlighted category's history (one query; a year is small).
    wanted = {(p.asin, p.sub.category_id) for p in products.values() if p.sub}
    oldest = latest - timedelta(days=max(d for _, d in HISTORY) + 40)
    by_day: dict[tuple[str, str], dict[date, int]] = defaultdict(dict)
    for asin, category_id, day, rank in db.execute(select(AmazonRank.asin, AmazonRank.category_id, AmazonRank.snapshot_date,
                                                          AmazonRank.rank).where(
            AmazonRank.marketplace == marketplace, AmazonRank.asin.in_(list(products)), AmazonRank.snapshot_date >= oldest)):
        if (asin, category_id) in wanted:
            by_day[(asin, category_id)][day] = rank
    best = dict(db.execute(select(AmazonRank.asin.concat("|").concat(AmazonRank.category_id), func.min(AmazonRank.rank)).where(
        AmazonRank.marketplace == marketplace, AmazonRank.asin.in_(list(products))).group_by(AmazonRank.asin, AmazonRank.category_id)).all())
    for p in products.values():
        if not p.sub:
            continue
        days = by_day[(p.asin, p.sub.category_id)]
        p.history = {label: _rank_on(days, latest - timedelta(days=back), back) for label, back in HISTORY}
        p.trend = sorted((d, r) for d, r in days.items() if d > latest - timedelta(days=TREND_DAYS))
        p.best = best.get(f"{p.asin}|{p.sub.category_id}")

    # Which SKUs, names and pictures; units in the last 7 days.
    skus_by_asin: dict[str, list[Sku]] = defaultdict(list)
    for s in db.scalars(select(Sku).where(Sku.asin.in_(list(products)), Sku.is_parent.is_(False)).order_by(Sku.seller_sku)):
        skus_by_asin[s.asin.upper()].append(s)
    units = defaultdict(int)
    sku_asin = {s.id: a for a, skus in skus_by_asin.items() for s in skus}
    for sku_id, n in db.execute(select(DailySales.sku_id, func.sum(DailySales.units)).where(
            DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.sku_id.in_(list(sku_asin) or [0]),
            DailySales.date > today - timedelta(days=7)).group_by(DailySales.sku_id)):
        units[sku_asin[sku_id]] += int(n or 0)
    for asin, p in products.items():
        skus = skus_by_asin.get(asin, [])
        # The one that sells (FBA before FBM by name), for the name, picture and link.
        lead = max(skus, key=lambda s: (s.listing_status == "active", s.fulfillment_channel != "FBM"), default=None)
        if lead is not None:
            p.sku, p.sku_id, p.title, p.image = lead.seller_sku, lead.id, lead.title or "", lead.display_image
            family = lead.master_product.family if lead.master_product else None
            if family is not None:
                p.family_key, p.family_name = f"family:{family.id}", family.name
            elif lead.parent_asin:
                p.family_key = f"parent:{lead.parent_asin}"
        p.family_key = p.family_key or f"asin:{asin}"
        p.units_7d = units.get(asin, 0)
    _hints(db, marketplace, today, products, skus_by_asin, symbol)

    families = group(products.values())
    rows = families
    ranked = [p for p in rows if p.rank is not None]
    movers = [p for p in ranked if p.change("10D") is not None]

    def ratio(p):  # how far it moved, relative: #40 → #20 counts like #400 → #200
        then = p.history["10D"]
        return (Decimal(then) - p.rank) / then

    return {"families": families, "products": sorted(products.values(), key=_order), "run": run, "latest": latest,
            "kpis": {"ranked": len(ranked), "top": {n: sum(1 for p in ranked if p.rank <= n) for n in TOP},
                     "up": sum(1 for p in rows if p.moved == "up"), "down": sum(1 for p in rows if p.moved == "down"),
                     "climber": max(movers, key=ratio, default=None) if any(ratio(p) > 0 for p in movers) else None,
                     "faller": min(movers, key=ratio, default=None) if any(ratio(p) < 0 for p in movers) else None,
                     "days": len(set(d for days in by_day.values() for d in days))}}
