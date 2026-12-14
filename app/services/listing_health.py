"""Reports → Amazon reports → Listing Health: is each listing buyable, what Amazon says is wrong with
it, how complete its content is, and how it sells (Sales & Traffic: Buy Box, conversion).

- Loading (sync_listing_health, daily): the Listings Items API (getListingsItem) for every SKU
  Homiely sells in the marketplace (active Amazon listings and anything sold in the last 90 days):
  Amazon's status (BUYABLE, DISCOVERABLE), its issues (errors, warnings) and the content (title,
  bullet points, description, images, search terms) and price. Needs the seller ID
  (amazon_ads.seller_id). One row per day and SKU, kept KEEP_DAYS days.
- Content score (0-100): title 40-200 characters that Amazon doesn't object to (25), 5 bullet points (25), 7+ images (25), a
  description of 200+ characters (10), backend search terms of 100-249 bytes (15).
- The page: cards, "Fix first" (not buyable, errors, Buy Box lost, low conversion, warnings, content
  gaps), and every listing with its checks and Amazon's messages. Each problem says why (Amazon's
  message, the FBA stock, the offer) and what to do (`advice`, rules, no AI).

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
from app.models import DailySales, InventorySnapshot, MarketplaceListing, Sku, SyncRun
from app.services.families import asin_info

JOB = "sync_listing_health"
KEEP_DAYS = 60
SOLD_DAYS = 90
INACTIVE = ("inactive", "incomplete", "closed", "deleted")
TITLE_RANGE = (40, 200)
BULLETS_WANTED = 5
IMAGES_WANTED = 7
DESCRIPTION_MIN = 200
KEYWORDS_RANGE = (100, 249)  # bytes: Amazon indexes up to 249
GOOD_SCORE = 70
SALES_DAYS = 30  # the selling figures beside each listing
BUY_BOX_LOW = Decimal(90)
LOW_CONVERSION_SHARE = Decimal("0.5")
MIN_SESSIONS = 30
SELLER_CENTRAL = {"UK": "https://sellercentral.amazon.co.uk", "FR": "https://sellercentral.amazon.fr"}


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
    fba: bool = True
    stock: int | None = None  # available at Amazon (FBA), latest count
    inbound: int = 0
    advice: list = field(default_factory=list)  # [(kind, why, what to do)], the most urgent first

    @property
    def title_issue(self) -> dict | None:
        """Amazon's own message about the title (item_name), if any."""
        return next((x for x in self.issues if "item_name" in (x.get("attributes") or [])
                     or "item name" in (x.get("message") or "").lower()), None)

    @property
    def buyable(self) -> bool:
        return self.row.found and "BUYABLE" in (self.row.status or "").split(",")

    @property
    def checks(self) -> list[tuple[str, bool, str, int]]:
        """(what, passed, detail, points): the content score's parts."""
        r = self.row
        title_ok = TITLE_RANGE[0] <= r.title_length <= TITLE_RANGE[1] and self.title_issue is None
        keywords_ok = KEYWORDS_RANGE[0] <= r.keywords_bytes <= KEYWORDS_RANGE[1]
        return [
            ("Title", title_ok, f"{r.title_length} characters (aim {TITLE_RANGE[0]}-{TITLE_RANGE[1]}"
             f"{', and what Amazon asks below' if self.title_issue else ''})", 25 if title_ok else (10 if r.title_length else 0)),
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


def latest_stock(db: Session, marketplace: str, sku_ids: list[int]) -> dict[int, tuple[int, int]]:
    """Each SKU's latest FBA count in the marketplace: (available, inbound)."""
    latest = (select(InventorySnapshot.sku_id, func.max(InventorySnapshot.captured_at).label("at"))
              .where(InventorySnapshot.marketplace == marketplace, InventorySnapshot.sku_id.in_(sku_ids or [0]))
              .group_by(InventorySnapshot.sku_id).subquery())
    rows = db.scalars(select(InventorySnapshot).join(latest, (InventorySnapshot.sku_id == latest.c.sku_id)
                                                     & (InventorySnapshot.captured_at == latest.c.at))
                      .where(InventorySnapshot.marketplace == marketplace))
    return {s.sku_id: (s.fulfillable or 0, (s.inbound_working or 0) + (s.inbound_shipped or 0) + (s.inbound_receiving or 0)) for s in rows}


# What to do about an Amazon message, by what it's about (first match wins): (words in the message or
# its attribute names, the step).
ISSUE_STEPS = [
    (("item name", "item_name", "title"), "Edit the title in Seller Central (Edit listing → Product details → Item name) as Amazon asks: "
                                          "{title_hint}."),
    (("main image", "image", "picture", "photo"), "Replace the main image: pure white background (RGB 255,255,255), the product filling "
                                                  "85% of it, 1,000+ pixels on the longest side, no text, logos or props."),
    (("price", "pricing"), "Check the price in Manage All Inventory → Price: Amazon thinks it's out of line (a \"potential pricing "
                           "error\" sets the offer inactive). Confirm it or correct it; the offer comes back once accepted."),
    (("brand",), "Check the brand name matches your registered brand exactly (Homiely), or apply in Brand Registry."),
    (("approval", "restricted", "gated", "not authorized", "not authorised"), "This needs Amazon's approval for the category or "
                                                                               "product: Catalogue → Add products → Show limited "
                                                                               "products, or Performance → Account Health."),
    (("dangerous", "hazmat", "safety data", "battery", "batteries"), "Amazon wants safety information (dangerous goods review): upload "
                                                                     "the Safety Data Sheet or exemption sheet in Manage Your "
                                                                     "Compliance."),
    (("compliance", "gpsr", "responsible person", "manufacturer"), "Add the compliance details Amazon asks for (GPSR: manufacturer "
                                                                    "and responsible person, safety information) in Manage Your "
                                                                    "Compliance or Edit listing."),
    (("variation", "parent"), "Fix the variation family in Edit listing → Variations (the child's theme value, e.g. size or colour)."),
    (("barcode", "gtin", "upc", "ean"), "Check the barcode (EAN/GTIN) or the GTIN exemption on the listing."),
]


def _step(issue: dict, item: "Listing") -> str:
    text = f"{issue.get('message') or ''} {' '.join(issue.get('attributes') or [])}".lower()
    for words, step in ISSUE_STEPS:
        if any(w in text for w in words):
            hint = f"it is {item.row.title_length} characters now" if item.row.found else "check the title"
            return step.format(title_hint=hint)
    if issue.get("attributes"):
        return f"Fill in or correct {', '.join(issue['attributes'])} in Edit listing (the field Amazon names)."
    return "Open the listing in Seller Central (Catalogue → Fix listings, or Edit listing) and change what Amazon's message names."


def advice(item: "Listing", account_conversion: Decimal | None) -> list[tuple[int, str, str, str]]:
    """A listing's problems: (priority 0 most urgent .. 5, label, why, what to do)."""
    r, out = item.row, []
    errors = [x for x in item.issues if x.get("severity") == "ERROR"]
    warnings = [x for x in item.issues if x.get("severity") == "WARNING"]
    if not r.found:
        out.append((0, "Not on Amazon", "Amazon has no listing for this SKU in this marketplace.",
                    "If you sell it here: create the offer (Catalogue → Add products, with the ASIN). If not: the SKU is listed here "
                    "only because it sold here in the last 90 days or is in the listings report; nothing to do once it stops."))
        return out
    statuses = set((r.status or "").split(","))
    if not item.buyable:
        hidden = "DISCOVERABLE" not in statuses
        if errors:
            why = f"Amazon's error: {errors[0]['message']}" + (" (and the listing is hidden from search)" if hidden else "")
            todo = _step(errors[0], item)
        elif item.fba and item.stock == 0:
            why = "Out of stock at Amazon (0 available" + (f"; {item.inbound} on the way" if item.inbound else "") + ")."
            todo = (f"It comes back by itself when the {item.inbound} inbound are received." if item.inbound
                    else "Send stock to Amazon (Shipments), or switch it to FBM if you can ship it yourself.")
        elif r.price is None:
            why = "The offer has no price, so it can't be bought."
            todo = "Set a price in Manage All Inventory (or check it isn't held as a potential pricing error)."
        elif not item.fba:
            why = "The FBM offer isn't active (usually quantity 0)."
            todo = "Set the quantity you have in Manage All Inventory → Quantity."
        else:
            why = "Amazon lists it but the offer isn't active" + (" and it's hidden from search" if hidden else "") + \
                  (f" ({item.stock} available at Amazon)." if item.stock else ".")
            todo = ("Open it in Manage All Inventory: the status column says why (e.g. Inactive – price alert, "
                    "closed, or awaiting approval) and offers the fix.")
        out.append((0, "Can't be bought", why, todo))
    elif errors:
        out.append((1, f"{len(errors)} error{'s' if len(errors) > 1 else ''}", errors[0]["message"], _step(errors[0], item)))
    if item.buyable and item.buy_box is not None and item.buy_box < BUY_BOX_LOW and item.page_views >= 20:
        out.append((2, "Buy Box lost", f"You had the Buy Box on {item.buy_box}% of page views in {SALES_DAYS} days.",
                    "Compare your price with the other offers (Manage All Inventory → the Buy Box price), and check the "
                    "stock; another seller or Amazon sells instead of you."))
    if (item.buyable and account_conversion and item.conversion is not None and item.sessions >= MIN_SESSIONS
            and item.conversion < account_conversion * LOW_CONVERSION_SHARE):
        out.append((3, "Low conversion", f"{item.sessions:,} sessions, conversion {item.conversion}% (the account's {account_conversion}%).",
                    "Visitors look and leave: compare the price with similar products, improve the main image and the first "
                    "two bullet points, and check the reviews (answer or fix the common complaint)."))
    if warnings and item.buyable and not errors:
        out.append((4, f"{len(warnings)} warning{'s' if len(warnings) > 1 else ''}", warnings[0]["message"], _step(warnings[0], item)))
    gaps = content_steps(item)
    if item.score is not None and item.score < GOOD_SCORE and gaps:
        out.append((5, f"Content {item.score}/100", "Missing: " + ", ".join(what.lower() for what, _ in gaps) + ".",
                    " ".join(step for _, step in gaps)))
    return out


def content_steps(item: "Listing") -> list[tuple[str, str]]:
    """(what, the step) for each content check the listing fails."""
    r, steps = item.row, []
    if item.title_issue is None and not TITLE_RANGE[0] <= r.title_length <= TITLE_RANGE[1]:
        steps.append(("Title", f"Title: {r.title_length} characters; write {TITLE_RANGE[0]}-{TITLE_RANGE[1]}: brand, what it is, "
                               "the key feature, size or quantity, colour."))
    if r.bullets < BULLETS_WANTED:
        steps.append(("Bullet points", f"Add {BULLETS_WANTED - r.bullets} bullet point{'s' if BULLETS_WANTED - r.bullets > 1 else ''} "
                                       f"(has {r.bullets} of {BULLETS_WANTED}): one benefit each, then the facts (size, material, "
                                       "care, what's in the box)."))
    if r.images < IMAGES_WANTED:
        steps.append(("Images", f"Add {IMAGES_WANTED - r.images} image{'s' if IMAGES_WANTED - r.images > 1 else ''} (has {r.images}, "
                                f"aim {IMAGES_WANTED}+): in use, close-ups, dimensions, what's in the box, a lifestyle photo."))
    if r.description_length < DESCRIPTION_MIN:
        steps.append(("Description", f"Write a description of {DESCRIPTION_MIN}+ characters (has {r.description_length}); "
                                     "not needed if the listing has A+ content, which replaces it."))
    if r.keywords_bytes > KEYWORDS_RANGE[1]:
        steps.append(("Search terms", f"Cut the search terms to {KEYWORDS_RANGE[1]} bytes (has {r.keywords_bytes}): over that, "
                                      "Amazon ignores them all."))
    elif r.keywords_bytes < KEYWORDS_RANGE[0]:
        steps.append(("Search terms", f"Add backend search terms (has {r.keywords_bytes} of {KEYWORDS_RANGE[0]}-{KEYWORDS_RANGE[1]} "
                                      "bytes; Edit listing → Keywords): other words shoppers use, spellings and uses not "
                                      "already in the title; spaces, no commas, no brand names."))
    return steps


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
    stock = latest_stock(db, marketplace, [s.id for s in skus.values()])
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
        if sku:
            item.fba = (sku.fulfillment_channel or "FBA").upper() != "FBM"
            if sku.id in stock:
                item.stock, item.inbound = stock[sku.id]
        listings.append(item)

    # Each listing's problems, why and what to do; "Fix first": the worst first, then by what it sells.
    fixes = []
    for item in listings:
        item.advice = advice(item, account_conversion)
        fixes += [(prio, label, item, why, todo) for prio, label, why, todo in item.advice]
    fixes.sort(key=lambda f: (f[0], -f[2].units_sold, f[2].row.seller_sku))

    found = [x for x in listings if x.row.found]
    scores = [x.score for x in found if x.score is not None]
    listings.sort(key=lambda x: ({"not_buyable": 0, "errors": 1, "warnings": 2, "ok": 3}[x.state], -x.units_sold, x.row.seller_sku))
    return {"run": run, "latest": latest, "listings": listings, "fixes": fixes, "account_conversion": account_conversion,
            "seller_central": SELLER_CENTRAL.get(marketplace, SELLER_CENTRAL["UK"]),
            "traffic": bool(traffic),
            "kpis": {"listings": len(listings), "buyable": sum(1 for x in listings if x.buyable),
                     "not_buyable": sum(1 for x in listings if not x.buyable), "errors": sum(1 for x in listings if x.row.errors and x.row.found),
                     "warnings": sum(1 for x in listings if x.row.warnings), "score": round(sum(scores) / len(scores)) if scores else None,
                     "content_gaps": sum(1 for s in scores if s < GOOD_SCORE),
                     "buy_box_lost": sum(1 for x in listings if x.buy_box is not None and x.buy_box < BUY_BOX_LOW and x.page_views >= 20),
                     "newly_unbuyable": sum(1 for x in listings if x.was_buyable and not x.buyable)}}
