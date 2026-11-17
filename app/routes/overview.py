"""Overview: health of the SKUs on the Stock tab, what needs ordering, and sales trends.

Based on SKUs ticked "Show in Stock" and not archived. Visible to every role.
"""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.config import get_settings
from app.db import get_db
from app.models import Sku, SyncRun, User
from app.services.accounts import can
from app.services.amazon_inbound import last_checked, needing_attention
from app.services.permissions import landing_page
from app.services.forecast import GREEN, ORANGE, RED
from app.services.sales import daily_series, local_today, sku_statuses, units_between, units_by_sku
from app.services.skus import listed_skus
from app.services.trends import (
    DAILY_POINTS_UP_TO,
    TREND_PERIODS,
    best_sellers,
    chart_points,
    top_movers,
)
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

MOVERS_DAYS = 30
METRICS = {"units": "Units sold", "sales": "Sales (£)"}
DEFAULT_METRIC, DEFAULT_PERIOD = "sales", 30  # Sales (£), last 30 days, all products


def last_sync(db: Session, job: str = "sync_inventory") -> dict[str, SyncRun | None]:
    newest = db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()))
    success = db.scalar(
        select(SyncRun)
        .where(SyncRun.job == job, SyncRun.status == "success")
        .order_by(SyncRun.id.desc())
    )
    return {"newest": newest, "success": success}


def trend_context(
    db: Session, skus: list[Sku], today: date, metric: str, period: int, product: str
) -> dict:
    """Everything the sales trend chart needs. Unknown choices fall back to the defaults."""
    if metric not in METRICS:
        metric = DEFAULT_METRIC
    if period not in TREND_PERIODS:
        period = DEFAULT_PERIOD
    chosen = next((s for s in skus if str(s.id) == product), None)
    ids = [chosen.id] if chosen else [s.id for s in skus]

    daily = daily_series(db, ids, today - timedelta(days=period - 1), today, metric)
    points = chart_points(daily, period)
    total = sum(value for _, value in daily)
    return {
        "skus": skus,
        "metric": metric,
        "metrics": METRICS,
        "period": period,
        "periods": TREND_PERIODS,
        "product": str(chosen.id) if chosen else "all",
        "chosen": chosen,
        "weekly": period > DAILY_POINTS_UP_TO,
        "labels": [f"{d:%d/%m}" for d, _ in points],
        # Not "values": in a template, t.values would find the dict's .values() method instead.
        "series": [round(v, 2) for _, v in points],
        "total": f"£{total:,.0f}" if metric == "sales" else f"{int(total):,} unit{'s' if total != 1 else ''}",
    }


@router.get("/")
def overview(
    request: Request,
    metric: str = DEFAULT_METRIC,
    period: int = DEFAULT_PERIOD,
    product: str = "all",
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if not can(user, "overview.view"):
        # The home page after login: roles without Overview (HR) start on their own page.
        return RedirectResponse(landing_page(user.role), status_code=303)
    skus = listed_skus(db, only_ticked=True)
    if not skus:
        return templates.TemplateResponse(request, "overview.html", {"skus": []})

    today = local_today()
    ids = [s.id for s in skus]
    by_id = {s.id: s for s in skus}
    statuses = sku_statuses(db, skus, today)

    counts = {colour: 0 for colour in (RED, ORANGE, GREEN)}
    for status, _ in statuses.values():
        counts[status.colour] += 1
    # Red first, then orange; within each, the fewest days left first.
    action = sorted(
        (s for s in skus if statuses[s.id][0].colour in (RED, ORANGE)),
        key=lambda s: (statuses[s.id][0].colour != RED, statuses[s.id][0].days_left, s.seller_sku),
    )

    current = units_between(db, ids, today - timedelta(days=MOVERS_DAYS - 1), today)
    previous = units_between(
        db, ids, today - timedelta(days=2 * MOVERS_DAYS - 1), today - timedelta(days=MOVERS_DAYS)
    )
    rises, drops = top_movers(current, previous)
    # eBay: master products linked to eBay, the same windows and rules.
    from app.models import ProductVariant
    from app.services import ebay
    ebay_current, ebay_note = ebay.units_by_product(db, today - timedelta(days=MOVERS_DAYS - 1), today)
    ebay_previous, _ = ebay.units_by_product(db, today - timedelta(days=2 * MOVERS_DAYS - 1), today - timedelta(days=MOVERS_DAYS))
    ebay_rises, ebay_drops = top_movers(ebay_current, ebay_previous) if ebay_current is not None and ebay_previous is not None else ([], [])
    ebay_best = best_sellers(ebay_current) if ebay_current is not None else []
    ebay_products = {p.id: p for p in db.scalars(select(ProductVariant).where(
        ProductVariant.id.in_([m.sku_id for m in ebay_rises + ebay_drops] + [i for i, _ in ebay_best] or [-1])))}

    # Amazon France: every SKU that sold there (French listings can be SKUs of their own).
    fr_synced = "FR" in get_settings().sales_marketplace_list
    fr_best = best_sellers(units_by_sku(db, "FR", today - timedelta(days=MOVERS_DAYS - 1), today)) if fr_synced else []
    fr_skus = {s.id: s for s in db.scalars(select(Sku).where(Sku.id.in_([i for i, _ in fr_best] or [-1])))}

    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "skus": skus,
            "by_id": by_id,
            "fr_best": fr_best,
            "fr_skus": fr_skus,
            "fr_synced": fr_synced,
            "statuses": statuses,
            "counts": counts,
            "action": action,
            "trend": trend_context(db, skus, today, metric, period, product),
            "rises": rises,
            "drops": drops,
            "ebay_rises": ebay_rises,
            "ebay_drops": ebay_drops,
            "ebay_products": ebay_products,
            "ebay_note": ebay_note,
            "best": best_sellers(current),
            "ebay_best": ebay_best,
            "movers_days": MOVERS_DAYS,
            "sync": last_sync(db),
            # Action needed, right: Amazon's inbound shipments with a problem (cached by the sync).
            "amazon_rows": needing_attention(db, today, get_settings().marketplaces),
            "amazon_checked": last_checked(db),
        },
    )


@router.get("/overview/trend", dependencies=[Depends(require("overview.view"))])
def trend(
    request: Request,
    metric: str = DEFAULT_METRIC,
    period: int = DEFAULT_PERIOD,
    product: str = "all",
    db: Session = Depends(get_db),
):
    """Just the sales trend section, swapped in by htmx when a control changes."""
    skus = listed_skus(db, only_ticked=True)
    return templates.TemplateResponse(
        request,
        "_trend.html",
        {"trend": trend_context(db, skus, local_today(), metric, period, product)},
    )
