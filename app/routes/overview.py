"""Overview: health of the SKUs on the Stock tab, what needs ordering, and sales trends.

Based on SKUs ticked "Show in Stock" and not archived. Visible to every role.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import SyncRun
from app.services.forecast import GREEN, ORANGE, RED
from app.services.sales import daily_totals, local_today, sku_statuses, units_between
from app.services.skus import listed_skus
from app.services.trends import best_sellers, top_movers
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

TREND_DAYS = 90
MOVERS_DAYS = 30


def last_sync(db: Session, job: str = "sync_inventory") -> dict[str, SyncRun | None]:
    newest = db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()))
    success = db.scalar(
        select(SyncRun)
        .where(SyncRun.job == job, SyncRun.status == "success")
        .order_by(SyncRun.id.desc())
    )
    return {"newest": newest, "success": success}


@router.get("/")
def overview(request: Request, db: Session = Depends(get_db)):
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

    trend = daily_totals(db, ids, today - timedelta(days=TREND_DAYS - 1), today)
    current = units_between(db, ids, today - timedelta(days=MOVERS_DAYS - 1), today)
    previous = units_between(
        db, ids, today - timedelta(days=2 * MOVERS_DAYS - 1), today - timedelta(days=MOVERS_DAYS)
    )
    rises, drops = top_movers(current, previous)

    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "skus": skus,
            "by_id": by_id,
            "statuses": statuses,
            "counts": counts,
            "action": action,
            "trend_labels": [f"{d.day} {d:%b}" for d, _ in trend],
            "trend_values": [units for _, units in trend],
            "trend_days": TREND_DAYS,
            "rises": rises,
            "drops": drops,
            "best": best_sellers(current),
            "movers_days": MOVERS_DAYS,
            "sync": last_sync(db),
        },
    )
