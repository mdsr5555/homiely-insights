"""Connected accounts (account menu): eBay, Amazon (Seller Central and Amazon Ads), Support AI and
the server's other settings, each with its connection, syncs (Sync now) and history.

Super admins (settings.manage). The connect / disconnect / sync forms post to the existing routes
(/ebay/…, /amazon-ads/…), which come back here; Amazon's Sync now posts to /accounts/sync/{job}.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.services import connected, manual_sync
from app.templating import flash, templates

router = APIRouter(prefix="/accounts", dependencies=[Depends(require("settings.manage"))])


@router.get("")
def accounts_home():
    return RedirectResponse("/accounts/ebay", status_code=303)


@router.post("/sync/{job}")
def sync_now(job: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require("settings.manage"))):
    """Sync now: queue that sync for the worker (one at a time, each at most every few minutes)."""
    try:
        row = manual_sync.request(db, job, user)
        db.commit()
    except manual_sync.ManualSyncError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"{manual_sync.JOBS[row.job]}: sync queued. It starts within 15 seconds; this page shows its progress.")
    back = "support" if job in manual_sync.SUPPORT_JOBS else "amazon"
    return RedirectResponse(f"/accounts/{back}", status_code=303)


def _ebay(request: Request, db: Session) -> dict:
    from app.routes.ebay import connection_context

    return {**connection_context(request, db), "ebay_syncs": connected.ebay_syncs(db), "ebay_schedule": connected.EBAY_SCHEDULE if get_settings().ebay_syncs_scheduled
            else "Not scheduled in this copy: Sync now only"}


def _amazon(db: Session) -> dict:
    from app.services import amazon_ads, pnl
    from app.services.sales import sales_history_start

    return {
        "seller_jobs": connected.job_rows(db, connected.SELLER_JOBS, connected.AMAZON_SCHEDULE),
        "seller_history": manual_sync.history_many(db, connected.SELLER_JOBS, labels=connected.LABELS),
        "sales_history_start": sales_history_start(db), "marketplaces": get_settings().marketplaces,
        "server_keys": bool(get_settings().sp_refresh_token.get_secret_value().strip()),
        "ads_job": connected.job_rows(db, ["sync_amazon_ads"], connected.AMAZON_SCHEDULE)[0],
        "ads_configured": amazon_ads.configured(), "ads_connection": amazon_ads.connection(db),
        "ads_connected": amazon_ads.connected(db), "ads_profiles": amazon_ads.profiles(db), "ads_markets": pnl.ACCOUNTS,
        "ads_pending": amazon_ads.pending_reports(db) if amazon_ads.connected(db) else [],
        "ads_wait": manual_sync.amazon_wait(db, "sync_amazon_ads"),
        "ads_history": manual_sync.history(db, "sync_amazon_ads", also={"collect_amazon_ads": "Collected automatically"}),
    }


def _support(db: Session) -> dict:
    from app.support import ai
    from app.support.ebay import cases, deletion

    s = get_settings()
    return {
        "ai_ready": ai.configured(), "ai_model": ai.model(), "ai_effort": s.support_ai_effort,
        "ai_spent": ai.spent_this_month(db), "ai_budget": ai.budget(), "ai_calls": ai.calls_this_month(db), "ai_refused": ai.key_refused(db),
        "support_job": connected.job_rows(db, ["support_ebay"], {"support_ebay": "Every 30 minutes, 07:00 to 21:00" if s.support_ebay_scheduled
                                                              else "Off (SUPPORT_EBAY_SCHEDULED): Check now only"})[0],
        "support_scheduled": s.syncs_scheduled and s.support_ebay_scheduled, "support_schedule": cases.schedule(),
        "support_writes": s.support_allow_writes,
        "deletion_url": deletion.endpoint_url(), "deletion_ready": deletion.verification_token() is not None,
        "support_history": manual_sync.history(db, "support_ebay"),
    }


def _other(request: Request, db: Session) -> dict:
    from app.services.accounts import can
    from app.services.backups import status as backup_status
    from app.services.landed_cost import today_rate

    return {
        "server": connected.server_settings(),
        "background": connected.job_rows(db, list(connected.BACKGROUND), connected.BACKGROUND),
        "rate": today_rate(db),
        "backups": backup_status() if can(request.state.user, "backups.view") else None,
    }


@router.get("/{tab}")
def accounts_page(tab: str, request: Request, db: Session = Depends(get_db)):
    if tab not in connected.TABS:
        raise HTTPException(status_code=404)
    context = {"tabs": connected.TABS, "tab": tab, "busy": manual_sync.busy(db),
               "minutes": get_settings().manual_sync_min_minutes}
    if tab == "ebay":
        context.update(_ebay(request, db))
    elif tab == "amazon":
        context.update(_amazon(db))
    elif tab == "support":
        context.update(_support(db))
    else:
        context.update(_other(request, db))
    return templates.TemplateResponse(request, "accounts/page.html", context)
