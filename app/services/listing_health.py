"""Reports → Amazon reports → Listing Health: is each listing buyable, what Amazon says is wrong with
it, how complete its content is, and how it sells (Sales & Traffic: Buy Box, conversion).

- Loading (sync_listing_health, daily): the Listings Items API (getListingsItem) for every SKU
  Homiely sells in the marketplace (active Amazon listings and anything sold in the last 90 days):
  Amazon's status (BUYABLE, DISCOVERABLE), its issues (errors, warnings) and the content (title,
  bullet points, description, images, search terms) and price. Needs the seller ID
  (amazon_ads.seller_id). One row per day and SKU, kept KEEP_DAYS days.
- Content score (0-100): title 80-200 characters (25), 5 bullet points (25), 7+ images (25), a
  description of 200+ characters (10), backend search terms of 100-249 bytes (15).
- The page: cards, "Fix first" (not buyable, errors, Buy Box lost, low conversion, warnings, content
  gaps), and every listing with its checks and Amazon's messages.

No buyer data: listing details only.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.amazon_listing_models import AmazonListingHealth, AmazonTraffic
from app.models import DailySales, MarketplaceListing, Sku, SyncRun
from app.services.families import asin_info

JOB = "sync_listing_health"
KEEP_DAYS = 60
SOLD_DAYS = 90
INACTIVE = ("inactive", "incomplete", "closed", "deleted")
TITLE_RANGE = (80, 200)
BULLETS_WANTED = 5
IMAGES_WANTED = 7
DESCRIPTION_MIN = 200
KEYWORDS_RANGE = (100, 249)  # bytes: Amazon indexes up to 249
GOOD_SCORE = 70
SALES_DAYS = 30  # the selling figures beside each listing
BUY_BOX_LOW = Decimal(90)
LOW_CONVERSION_SHARE = Decimal("0.5")
MIN_SESSIONS = 30


# ---------------------------------------------------------------- reading and storing


def skus_to_check(db: Session, marketplace: str, today: date) -> list[str]:
    """Active Amazon listings in the marketplace, and anything sold there in the last SOLD_DAYS."""
    found = {sku for sku, status in db.execute(select(MarketplaceListing.marketplace_sku, MarketplaceListing.listing_status).where(
        MarketplaceListing.provider == "amazon", MarketplaceListing.region == marketplace)) if sku and (status or "").strip().lower() not in INACTIVE}
    found |= set(db.scalars(select(Sku.seller_sku).distinct().join(DailySales, DailySales.sku_id == Sku.id).where(
        DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.units > 0,
        DailySales.date >= today - timedelta(days=SOLD_DAYS), Sku.is_parent.is_(False))))
    parents = set(db.scalars(select(Sku.seller_sku).where(Sku.is_parent.is_(True))))
    return sorted(s for s in found if s not in parents)


def _values(attributes: dict, name: str) -> list[str]:
    return [str(v.get("value")).strip() for v in attributes.get(name) or [] if isinstance(v, dict) and v.get("value")]


def parse_item(sku: str, payload: dict | None, marketplace_id: str) -> dict:
    """A getListingsItem payload -> an amazon_listing_health row's values (None: Amazon doesn't know the SKU)."""
    if payload is None:
        return {"seller_sku": sku, "found": False, "status": "", "errors": 1, "warnings": 0,
                "issues": json.dumps([{"code": "NOT_FOUND", "severity": "ERROR",
                                       "message": "Amazon has no listing for this SKU in this marketplace."}])}
    summary = next((s for s in payload.get("summaries") or [] if s.get("marketplaceId") in (None, marketplace_id)), {})
    attributes = payload.get("attributes") or {}
    title = (_values(attributes, "item_name") or [summary.get("itemName") or ""])[0]
    description = " ".join(_values(attributes, "product_description"))
    keywords = " ".join(_values(attributes, "generic_keyword"))
    images = sum(1 for name, value in attributes.items() if "image_locator" in name and "swatch" not in name and value)
    if not images and summary.get("mainImage"):
        images = 1
    price = None
    for offer in payload.get("offers") or []:
        if offer.get("marketplaceId") in (None, marketplace_id) and (offer.get("price") or {}).get("amount") is not None:
            price = Decimal(str(offer["price"]["amount"])).quantize(Decimal("0.01"))
            break
    issues = [{"code": i.get("code") or "", "message": i.get("message") or "", "severity": (i.get("severity") or "").upper(),
               "categories": i.get("categories") or [], "attributes": i.get("attributeNames") or []}
              for i in payload.get("issues") or []]
    return {"seller_sku": sku, "found": True, "asin": summary.get("asin"), "status": ",".join(summary.get("status") or []),
            "title": title or None, "title_length": len(title), "bullets": len(_values(attributes, "bullet_point")),
            "description_length": len(description), "images": images, "keywords_bytes": len(keywords.encode("utf-8")),
            "price": price, "errors": sum(1 for i in issues if i["severity"] == "ERROR"),
            "warnings": sum(1 for i in issues if i["severity"] == "WARNING"), "issues": json.dumps(issues)}


def store(db: Session, marketplace: str, rows: list[dict], today: date, now: datetime) -> int:
    """Today's rows replace any read earlier today; rows older than KEEP_DAYS go."""
    db.execute(delete(AmazonListingHealth).where(AmazonListingHealth.marketplace == marketplace,
                                                 (AmazonListingHealth.snapshot_date == today)
                                                 | (AmazonListingHealth.snapshot_date < today - timedelta(days=KEEP_DAYS))))
    for r in rows:
        db.add(AmazonListingHealth(snapshot_date=today, marketplace=marketplace, read_at=now, **r))
    db.flush()
    return len(rows)


def synced(db: Session) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.job == JOB).order_by(SyncRun.id.desc()).limit(1))


# ---------------------------------------------------------------- the page


@dataclass
class Listing:
    row: AmazonListingHealth
    sku_id: int | None = None
    name: str = ""
    image: str | None = None
    family: str = ""
    issues: list = field(default_factory=list)
    sessions: int = 0
    page_views: int = 0
    units_sold: int = 0  # the SKU's own units (orders), SALES_DAYS
    conversion: Decimal | None = None
    buy_box: Decimal | None = None
    was_buyable: bool | None = None  # a week ago

    @property
    def buyable(self) -> bool:
        return self.row.found and "BUYABLE" in (self.row.status or "").split(",")

    @property
    def checks(self) -> list[tuple[str, bool, str, int]]:
        """(what, passed, detail, points): the content score's parts."""
        r = self.row
        title_ok = TITLE_RANGE[0] <= r.title_length <= TITLE_RANGE[1]
        keywords_ok = KEYWORDS_RANGE[0] <= r.keywords_bytes <= KEYWORDS_RANGE[1]
        return [
            ("Title", title_ok, f"{r.title_length} characters (aim {TITLE_RANGE[0]}-{TITLE_RANGE[1]})", 25 if title_ok else (10 if r.title_length else 0)),
            ("Bullet points", r.bullets >= BULLETS_WANTED, f"{r.bullets} of {BULLETS_WANTED}", 5 * min(r.bullets, BULLETS_WANTED)),
            ("Images", r.images >= IMAGES_WANTED, f"{r.images} (aim {IMAGES_WANTED}+)", round(25 * min(r.images, IMAGES_WANTED) / IMAGES_WANTED)),
            ("Description", r.description_length >= DESCRIPTION_MIN, f"{r.description_length} characters (aim {DESCRIPTION_MIN}+)",
             10 if r.description_length >= DESCRIPTION_MIN else (5 if r.description_length else 0)),
            ("Search terms", keywords_ok, f"{r.keywords_bytes} bytes (aim {KEYWORDS_RANGE[0]}-{KEYWORDS_RANGE[1]}; over {KEYWORDS_RANGE[1]} is ignored)",
             15 if keywords_ok else (7 if 0 < r.keywords_bytes <= KEYWORDS_RANGE[1] else 0)),
        ]

    @property
    def score(self) -> int | None:
        return sum(points for *_, points in self.checks) if self.row.found else None

    @property
    def state(self) -> str:
        """"not_buyable", "errors", "warnings" or "ok"."""
        if not self.buyable:
            return "not_buyable"
        if self.row.errors:
            return "errors"
        if self.row.warnings:
            return "warnings"
        return "ok"


def page_data(db: Session, marketplace: str, today: date) -> dict:
    run = synced(db)
    latest = db.scalar(select(func.max(AmazonListingHealth.snapshot_date)).where(AmazonListingHealth.marketplace == marketplace))
    if latest is None:
        return {"run": run, "latest": None}
    rows = list(db.scalars(select(AmazonListingHealth).where(AmazonListingHealth.marketplace == marketplace,
                                                             AmazonListingHealth.snapshot_date == latest)))
    week_ago = db.scalar(select(func.max(AmazonListingHealth.snapshot_date)).where(
        AmazonListingHealth.marketplace == marketplace, AmazonListingHealth.snapshot_date <= latest - timedelta(days=7)))
    before = {r.seller_sku: r for r in db.scalars(select(AmazonListingHealth).where(
        AmazonListingHealth.marketplace == marketplace, AmazonListingHealth.snapshot_date == week_ago))} if week_ago else {}

    skus = {s.seller_sku: s for s in db.scalars(select(Sku).where(Sku.seller_sku.in_([r.seller_sku for r in rows] or [""])))}
    info = asin_info(db, [r.asin or (skus[r.seller_sku].asin if r.seller_sku in skus else None) for r in rows])
    # Selling figures, the last SALES_DAYS days: traffic by ASIN (shared by an ASIN's SKUs), units by SKU.
    start = today - timedelta(days=SALES_DAYS)
    traffic: dict[str, list] = {}
    for asin, sessions, views, units, buy_box_views in db.execute(select(
            AmazonTraffic.asin, func.sum(AmazonTraffic.sessions), func.sum(AmazonTraffic.page_views), func.sum(AmazonTraffic.units),
            func.sum(func.coalesce(AmazonTraffic.buy_box_pct, 0) * AmazonTraffic.page_views)).where(
            AmazonTraffic.marketplace == marketplace, AmazonTraffic.date >= start).group_by(AmazonTraffic.asin)):
        traffic[asin] = [int(sessions or 0), int(views or 0), int(units or 0), Decimal(buy_box_views or 0)]
    sold = dict(db.execute(select(DailySales.sku_id, func.sum(DailySales.units)).where(
        DailySales.channel == "amazon", DailySales.marketplace == marketplace, DailySales.date >= start).group_by(DailySales.sku_id)).all())
    account_sessions = sum(t[0] for t in traffic.values())
    account_conversion = (Decimal(sum(t[2] for t in traffic.values())) / account_sessions * 100).quantize(Decimal("0.1")) if account_sessions else None

    listings = []
    for r in rows:
        sku = skus.get(r.seller_sku)
        asin = (r.asin or (sku.asin if sku else "") or "").upper()
        i = info.get(asin)
        item = Listing(r, sku.id if sku else None, r.title or (sku.title if sku else "") or r.seller_sku,
                       (sku.display_image if sku else None) or (i.image if i else None), (i.family_name if i else "") or "")
        item.issues = sorted(json.loads(r.issues or "[]"), key=lambda x: (x.get("severity") != "ERROR", x.get("severity") != "WARNING"))
        if asin in traffic:
            sessions, views, units, buy_box_views = traffic[asin]
            item.sessions, item.page_views = sessions, views
            item.conversion = (Decimal(units) / sessions * 100).quantize(Decimal("0.1")) if sessions else None
            item.buy_box = (buy_box_views / views).quantize(Decimal("0.1")) if views else None
        item.units_sold = int(sold.get(sku.id, 0) or 0) if sku else 0
        if r.seller_sku in before:
            b = before[r.seller_sku]
            item.was_buyable = b.found and "BUYABLE" in (b.status or "").split(",")
        listings.append(item)

    # Fix first: the worst first, then by what the listing sells.
    fixes = []
    for item in listings:
        r = item.row
        if not r.found:
            fixes.append((0, "Not on Amazon", item, "Amazon has no listing for this SKU here: create it, or stop selling it under this SKU."))
        elif not item.buyable:
            why = next((x["message"] for x in item.issues if x.get("severity") == "ERROR"), "Amazon lists it but customers can't buy it")
            fixes.append((0, "Can't be bought", item, why))
        elif r.errors:
            fixes.append((1, f"{r.errors} error{'s' if r.errors > 1 else ''}", item, item.issues[0]["message"] if item.issues else ""))
        if item.buyable and item.buy_box is not None and item.buy_box < BUY_BOX_LOW and item.page_views >= 20:
            fixes.append((2, "Buy Box lost", item, f"Buy Box on {item.buy_box}% of page views in {SALES_DAYS} days: check the price "
                                                   "against other offers, and stock."))
        if (item.buyable and account_conversion and item.conversion is not None and item.sessions >= MIN_SESSIONS
                and item.conversion < account_conversion * LOW_CONVERSION_SHARE):
            fixes.append((3, "Low conversion", item, f"{item.sessions:,} sessions, conversion {item.conversion}% (the account's "
                                                     f"{account_conversion}%): main image, price, reviews, bullet points."))
        if r.found and r.warnings and not r.errors:
            fixes.append((4, f"{r.warnings} warning{'s' if r.warnings > 1 else ''}", item,
                          next((x["message"] for x in item.issues if x.get("severity") == "WARNING"), "")))
        if r.found and item.score is not None and item.score < GOOD_SCORE:
            missing = ", ".join(f"{what.lower()} {detail}" for what, ok, detail, _ in item.checks if not ok)
            fixes.append((5, f"Content {item.score}/100", item, f"Improve: {missing}."))
    fixes.sort(key=lambda f: (f[0], -f[2].units_sold, f[2].row.seller_sku))

    found = [x for x in listings if x.row.found]
    scores = [x.score for x in found if x.score is not None]
    listings.sort(key=lambda x: ({"not_buyable": 0, "errors": 1, "warnings": 2, "ok": 3}[x.state], -x.units_sold, x.row.seller_sku))
    return {"run": run, "latest": latest, "listings": listings, "fixes": fixes, "account_conversion": account_conversion,
            "traffic": bool(traffic),
            "kpis": {"listings": len(listings), "buyable": sum(1 for x in listings if x.buyable),
                     "not_buyable": sum(1 for x in listings if not x.buyable), "errors": sum(1 for x in listings if x.row.errors and x.row.found),
                     "warnings": sum(1 for x in listings if x.row.warnings), "score": round(sum(scores) / len(scores)) if scores else None,
                     "content_gaps": sum(1 for s in scores if s < GOOD_SCORE),
                     "buy_box_lost": sum(1 for x in listings if x.buy_box is not None and x.buy_box < BUY_BOX_LOW and x.page_views >= 20),
                     "newly_unbuyable": sum(1 for x in listings if x.was_buyable and not x.buyable)}}
