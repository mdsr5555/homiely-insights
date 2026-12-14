"""Overview: the sales pulse per channel, stock (FBA), Amazon shipments, listings and compliance
at a glance; what needs doing; top movers and best sellers (app/services/overview_board.py).

Stock is the FBA SKUs ticked "Show in Stock" and not archived. Visible to every role; each part
only to the roles that can see it.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import get_settings
from app.db import get_db
from app.models import Sku, SyncRun, User
from app.services.accounts import can
from app.services.amazon_inbound import last_checked, needing_attention
from app.services.permissions import landing_page
from app.services.forecast import GREEN, ORANGE, RED
from app.services.sales import local_today, sku_statuses, units_between, units_by_sku
from app.services.skus import listed_skus
from app.services.trends import best_sellers, top_movers
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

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
def overview(
    request: Request,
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
    # Stock: FBA SKUs only (FBM stock isn't Amazon's).
    fba = [s for s in skus if (s.fulfillment_channel or "").upper() != "FBM"]
    statuses = sku_statuses(db, fba, today)

    counts = {colour: 0 for colour in (RED, ORANGE, GREEN)}
    for status, _ in statuses.values():
        counts[status.colour] += 1
    # Red first, then orange; within each, the fewest days left first.
    action = sorted(
        (s for s in fba if statuses[s.id][0].colour in (RED, ORANGE)),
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
    fr_current = units_by_sku(db, "FR", today - timedelta(days=MOVERS_DAYS - 1), today) if fr_synced else {}
    fr_previous = units_by_sku(db, "FR", today - timedelta(days=2 * MOVERS_DAYS - 1), today - timedelta(days=MOVERS_DAYS)) if fr_synced else {}
    fr_best = best_sellers(fr_current)
    fr_rises, fr_drops = top_movers(fr_current, fr_previous)
    fr_skus = {s.id: s for s in db.scalars(select(Sku).where(
        Sku.id.in_([i for i, _ in fr_best] + [m.sku_id for m in fr_rises + fr_drops] or [-1])))}

    from app.services import overview_board
    amazon_rows = needing_attention(db, today, get_settings().marketplaces)
    listing_kpis = None
    if can(user, "reports.listing_health.view"):
        from app.services import listing_health
        listing_kpis = listing_health.page_data(db, "UK", today).get("kpis")
    checks = overview_board.compliance(db, user, today, amazon_rows if can(user, "shipments.view") else None, listing_kpis)

    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "skus": skus,
            "by_id": by_id,
            "fr_best": fr_best,
            "fr_skus": fr_skus,
            "fr_synced": fr_synced,
            "fr_rises": fr_rises,
            "fr_drops": fr_drops,
            "pulse": overview_board.sales_pulse(db, today, fr_synced),
            "pulse_days": overview_board.PULSE_DAYS,
            "checks": checks,
            "listing_kpis": listing_kpis,
            "fba_count": len(fba),
            "statuses": statuses,
            "counts": counts,
            "order_now_days": get_settings().order_now_days, "order_soon_days": get_settings().order_soon_days,
            "action": action,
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
            "amazon_rows": amazon_rows,
            "amazon_checked": last_checked(db),
        },
    )
