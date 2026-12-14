"""Reports → Amazon reports → Sales & Traffic: sessions, page views, conversion and Buy Box from
Amazon's Sales and Traffic report (GET_SALES_AND_TRAFFIC_REPORT, the Business Reports' figures).

- Loading (sync_sales_traffic, daily): one report for the last TOTAL_DAYS days by date (the account's
  day totals), and the per-ASIN report one day at a time (Amazon totals ASIN figures over a whole
  report): the last REFRESH_DAYS days again (Amazon restates them for about three days) and up to
  ASIN_DAYS_PER_RUN older days still missing, newest first, back to ASIN_DAYS_BACK days.
- The page: the account's figures for 7, 30 or 90 days against the same days before, a daily chart,
  "needs attention" (losing the Buy Box, conversion or traffic falling, many visits but few sales),
  and every product family with its variations.

Conversion is Amazon's "unit session percentage": units ordered ÷ sessions. Buy Box % is weighted by
page views (as Amazon's). Sales are ordered product sales, including VAT, in the account's currency.
No buyer data.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.amazon_listing_models import AmazonTraffic, AmazonTrafficDay
from app.models import SyncRun
from app.services.families import asin_info

JOB = "sync_sales_traffic"
REPORT = "GET_SALES_AND_TRAFFIC_REPORT"
TOTAL_DAYS = 120  # the day totals: one report a run
ASIN_DAYS_BACK = 120  # by ASIN: one report a day, back this far
REFRESH_DAYS = 2  # re-read by ASIN every run (Amazon restates recent days)
ASIN_DAYS_PER_RUN = 8  # and at most this many older missing days a run
PERIODS = {7: "Last 7 days", 30: "Last 30 days", 90: "Last 90 days"}
# Needs attention: thresholds.
BUY_BOX_LOW = Decimal(90)  # Buy Box % under this...
BUY_BOX_MIN_VIEWS = 20  # ...on at least this many page views
FALL_RATIO = Decimal("0.7")  # sessions or conversion 30% lower than the period before
FALL_MIN_SESSIONS = 30
RISE_RATIO = Decimal("1.5")
LOW_CONVERSION_SHARE = Decimal("0.5")  # under half the account's conversion...
LOW_CONVERSION_MIN_SESSIONS = 50  # ...on at least this many sessions
LIST_SIZE = 15
CENTS = Decimal("0.01")


# ---------------------------------------------------------------- reading and storing


def _n(value, cast=int):
    if isinstance(value, dict):
        value = value.get("amount")
    try:
        return cast(value) if value is not None else cast(0)
    except (TypeError, ValueError, ArithmeticError):
        return cast(0)


def _pct(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(CENTS)
    except ArithmeticError:
        return None


def parse(text: str) -> tuple[list[dict], list[dict]]:
    """The report's JSON -> (day totals, per-ASIN rows for the report's whole period)."""
    data = json.loads(text) if text else {}
    days = []
    for d in data.get("salesAndTrafficByDate") or []:
        s, t = d.get("salesByDate") or {}, d.get("trafficByDate") or {}
        days.append({"date": date.fromisoformat(str(d["date"])[:10]), "sessions": _n(t.get("sessions")), "page_views": _n(t.get("pageViews")),
                     "buy_box_pct": _pct(t.get("buyBoxPercentage")), "units": _n(s.get("unitsOrdered")),
                     "order_items": _n(s.get("totalOrderItems")), "sales": _n(s.get("orderedProductSales"), Decimal).quantize(CENTS),
                     "currency": (s.get("orderedProductSales") or {}).get("currencyCode")})
    asins = []
    for a in data.get("salesAndTrafficByAsin") or []:
        s, t = a.get("salesByAsin") or {}, a.get("trafficByAsin") or {}
        asin = (a.get("childAsin") or a.get("asin") or "").strip().upper()
        if not asin:
            continue
        asins.append({"asin": asin, "parent_asin": (a.get("parentAsin") or "").strip().upper() or None, "sessions": _n(t.get("sessions")),
                      "page_views": _n(t.get("pageViews")), "buy_box_pct": _pct(t.get("buyBoxPercentage")), "units": _n(s.get("unitsOrdered")),
                      "order_items": _n(s.get("totalOrderItems")), "sales": _n(s.get("orderedProductSales"), Decimal).quantize(CENTS)})
    return days, asins


def store_days(db: Session, marketplace: str, days: list[dict], now: datetime) -> int:
    """Day totals: each day replaced (asins_loaded kept)."""
    existing = {d.date: d for d in db.scalars(select(AmazonTrafficDay).where(
        AmazonTrafficDay.marketplace == marketplace, AmazonTrafficDay.date.in_([d["date"] for d in days] or [date.min])))}
    for d in days:
        row = existing.get(d["date"]) or AmazonTrafficDay(marketplace=marketplace, date=d["date"])
        for name, value in d.items():
            setattr(row, name, value)
        row.read_at = now
        db.add(row)
    db.flush()
    return len(days)


def store_asins(db: Session, marketplace: str, day: date, rows: list[dict], now: datetime) -> int:
    """One day's per-ASIN figures replace that day's, and mark the day loaded."""
    db.execute(delete(AmazonTraffic).where(AmazonTraffic.marketplace == marketplace, AmazonTraffic.date == day))
    for r in rows:
        db.add(AmazonTraffic(marketplace=marketplace, date=day, **r))
    total = db.scalar(select(AmazonTrafficDay).where(AmazonTrafficDay.marketplace == marketplace, AmazonTrafficDay.date == day))
    if total is None:
        total = AmazonTrafficDay(marketplace=marketplace, date=day, read_at=now)
        db.add(total)
    total.asins_loaded = True
    db.flush()
    return len(rows)


def asin_days_to_load(db: Session, marketplace: str, yesterday: date) -> list[date]:
    """The days to read by ASIN this run: the last REFRESH_DAYS, then missing ones, newest first."""
    loaded = set(db.scalars(select(AmazonTrafficDay.date).where(AmazonTrafficDay.marketplace == marketplace,
                                                                AmazonTrafficDay.asins_loaded.is_(True))))
    refresh = [yesterday - timedelta(days=i) for i in range(REFRESH_DAYS)]
    missing = [yesterday - timedelta(days=i) for i in range(REFRESH_DAYS, ASIN_DAYS_BACK)
               if yesterday - timedelta(days=i) not in loaded][:ASIN_DAYS_PER_RUN]
    return refresh + missing


def synced(db: Session) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.job == JOB).order_by(SyncRun.id.desc()).limit(1))


# ---------------------------------------------------------------- figures


@dataclass
class Figures:
    sessions: int = 0
    page_views: int = 0
    units: int = 0
    order_items: int = 0
    sales: Decimal = Decimal(0)
    buy_box_views: Decimal = Decimal(0)  # Σ buy box % × page views (for the weighted %)

    def add(self, r) -> None:
        self.sessions += r.sessions or 0
        self.page_views += r.page_views or 0
        self.units += r.units or 0
        self.order_items += r.order_items or 0
        self.sales += Decimal(r.sales or 0)
        if r.buy_box_pct is not None:
            self.buy_box_views += Decimal(r.buy_box_pct) * (r.page_views or 0)

    @property
    def conversion(self) -> Decimal | None:
        return (Decimal(self.units) / self.sessions * 100).quantize(Decimal("0.1")) if self.sessions else None

    @property
    def buy_box(self) -> Decimal | None:
        return (self.buy_box_views / self.page_views).quantize(Decimal("0.1")) if self.page_views else None

    @property
    def per_session(self) -> Decimal | None:
        return (self.sales / self.sessions).quantize(CENTS) if self.sessions else None


def change(now, before) -> Decimal | None:
    """% change (for counts and money)."""
    if now is None or not before:
        return None
    return ((Decimal(now) - Decimal(before)) / Decimal(before) * 100).quantize(Decimal("0.1"))


def points(now, before) -> Decimal | None:
    """Change in percentage points (for rates)."""
    return (Decimal(now) - Decimal(before)).quantize(Decimal("0.1")) if now is not None and before is not None else None


@dataclass
class Item:
    """A product (child ASIN) or a family on the page."""
    asin: str
    name: str = ""
    sku: str | None = None
    sku_id: int | None = None
    image: str | None = None
    now: Figures = field(default_factory=Figures)
    before: Figures = field(default_factory=Figures)
    members: list = field(default_factory=list)

    @property
    def sessions_change(self):
        return change(self.now.sessions, self.before.sessions)

    @property
    def conversion_change(self):
        return points(self.now.conversion, self.before.conversion)


def page_data(db: Session, marketplace: str, days: int = 30) -> dict:
    run = synced(db)
    latest = db.scalar(select(func.max(AmazonTrafficDay.date)).where(AmazonTrafficDay.marketplace == marketplace))
    if latest is None:
        return {"run": run, "latest": None}
    start = latest - timedelta(days=days - 1)
    before_start, before_end = start - timedelta(days=days), start - timedelta(days=1)

    total, total_before = Figures(), Figures()
    chart = []
    for d in db.scalars(select(AmazonTrafficDay).where(AmazonTrafficDay.marketplace == marketplace,
                                                       AmazonTrafficDay.date >= before_start, AmazonTrafficDay.date <= latest)
                        .order_by(AmazonTrafficDay.date)):
        (total if d.date >= start else total_before).add(d)
        if d.date >= start:
            chart.append(d)
    currency = next((d.currency for d in chart if d.currency), None)
    loaded = set(db.scalars(select(AmazonTrafficDay.date).where(AmazonTrafficDay.marketplace == marketplace, AmazonTrafficDay.asins_loaded.is_(True),
                                                                AmazonTrafficDay.date >= start, AmazonTrafficDay.date <= latest)))

    # By ASIN.
    items: dict[str, Item] = {}
    for r in db.scalars(select(AmazonTraffic).where(AmazonTraffic.marketplace == marketplace, AmazonTraffic.date >= before_start,
                                                    AmazonTraffic.date <= latest)):
        item = items.setdefault(r.asin, Item(r.asin))
        (item.now if r.date >= start else item.before).add(r)
    info = asin_info(db, items)
    families: dict[str, Item] = {}
    for asin, item in items.items():
        i = info[asin]
        item.name, item.sku, item.sku_id, item.image = i.title or asin, i.sku, i.sku_id, i.image
        family = families.setdefault(i.family_key, Item(asin, i.family_name))
        family.members.append(item)
        for part in ("now", "before"):
            mine, theirs = getattr(item, part), getattr(family, part)
            for name in ("sessions", "page_views", "units", "order_items", "sales", "buy_box_views"):
                setattr(theirs, name, getattr(theirs, name) + getattr(mine, name))
    for family in families.values():
        family.members.sort(key=lambda m: -m.now.sessions)
        lead = family.members[0]
        family.name = family.name or lead.name
        family.sku, family.sku_id, family.image = lead.sku, lead.sku_id, lead.image
        if len(family.members) == 1:
            family.asin = lead.asin

    # Needs attention, product by product (most sessions first within each kind).
    account_conversion = total.conversion
    attention = []
    for item in sorted(items.values(), key=lambda i: -i.now.sessions):
        n, b = item.now, item.before
        if n.buy_box is not None and n.buy_box < BUY_BOX_LOW and n.page_views >= BUY_BOX_MIN_VIEWS:
            attention.append(("buybox", item, f"Buy Box {n.buy_box}% of {n.page_views:,} page views: shoppers who don't get your offer "
                                              "buy from another seller or not at all. Check price, stock and the offer's condition."))
        if (n.conversion is not None and b.conversion and n.sessions >= FALL_MIN_SESSIONS and b.sessions >= FALL_MIN_SESSIONS
                and n.conversion < b.conversion * FALL_RATIO):
            attention.append(("conversion", item, f"Conversion {b.conversion}% → {n.conversion}%: check price, reviews, images and "
                                                  "whether a competitor is cheaper."))
        if b.sessions >= FALL_MIN_SESSIONS and n.sessions < b.sessions * FALL_RATIO:
            attention.append(("traffic", item, f"Sessions {b.sessions:,} → {n.sessions:,}: check the rank, ad spend and stock."))
        if (account_conversion and n.conversion is not None and n.sessions >= LOW_CONVERSION_MIN_SESSIONS
                and n.conversion < account_conversion * LOW_CONVERSION_SHARE):
            attention.append(("low", item, f"{n.sessions:,} sessions but conversion {n.conversion}% (the account's {account_conversion}%): "
                                           "visitors look and leave. Main image, price, reviews and bullet points."))
        if b.sessions >= FALL_MIN_SESSIONS and n.sessions >= b.sessions * RISE_RATIO:
            attention.append(("rising", item, f"Sessions {b.sessions:,} → {n.sessions:,}: make sure stock keeps up."))
    order = {"buybox": 0, "conversion": 1, "low": 2, "traffic": 3, "rising": 4}
    attention.sort(key=lambda a: (order[a[0]], -a[1].now.sessions))

    return {"run": run, "latest": latest, "start": start, "days": days, "before": (before_start, before_end), "currency": currency,
            "total": total, "total_before": total_before if total_before.sessions or total_before.units else None,
            "chart": chart, "asin_days": len(loaded), "attention": attention[:LIST_SIZE * 2],
            "attention_counts": {k: sum(1 for a in attention if a[0] == k) for k in order},
            "families": sorted(families.values(), key=lambda f: -f.now.sessions), "products": len(items)}


def chart_svg(chart: list[AmazonTrafficDay]) -> dict:
    """Bars (sessions) and a line (conversion) for the daily chart, in a 100 x 40 box."""
    if not chart:
        return {"bars": [], "line": "", "max_sessions": 0, "max_conversion": 0}
    top = max(d.sessions for d in chart) or 1
    conversions = [(Decimal(d.units) / d.sessions * 100) if d.sessions else Decimal(0) for d in chart]
    ctop = max(conversions) or Decimal(1)
    width = Decimal(100) / len(chart)
    bars = [{"x": float(width * i), "w": float(width * Decimal("0.8")), "h": float(Decimal(d.sessions) / top * 36),
             "day": d.date, "sessions": d.sessions, "units": d.units,
             "conversion": conversions[i].quantize(Decimal("0.1"))} for i, d in enumerate(chart)]
    line = " ".join(f"{float(width * i + width * Decimal('0.4')):.2f},{float(40 - c / ctop * 36):.2f}" for i, c in enumerate(conversions))
    return {"bars": bars, "line": line, "max_sessions": top, "max_conversion": ctop.quantize(Decimal("0.1"))}
