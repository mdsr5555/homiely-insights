"""Amazon Ads: connect (Login with Amazon, back to /amazon-ads/callback), choose the UK and FR
profiles, disconnect, and Sync now. Super admins (amazon_ads.manage); managed on Connected
accounts → Amazon, the figures on Reports → Amazon reports → Advertising."""
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import User
from app.services import amazon_ads, manual_sync, pnl
from app.templating import flash

router = APIRouter(prefix="/amazon-ads")
manage = require("amazon_ads.manage")
BACK = "/accounts/amazon#ads"


@router.post("/connect")
def connect(request: Request, user: User = Depends(manage)):
    if not amazon_ads.configured():
        flash(request, "Amazon Ads isn't set up on this server yet: AMAZON_ADS_CLIENT_ID, AMAZON_ADS_CLIENT_SECRET and "
                       "AMAZON_ADS_TOKEN_KEY go in its .env (Help & Guide → Amazon Ads).", "error")
        return RedirectResponse(BACK, 303)
    state = secrets.token_urlsafe(32)
    request.session["amazon_ads_oauth"] = {"state": state, "user": user.id,
                                           "expires": (datetime.now(UTC) + timedelta(minutes=10)).timestamp()}
    return RedirectResponse(amazon_ads.authorization_url(state), 303)


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db),
             user: User = Depends(manage)):
    expected = request.session.pop("amazon_ads_oauth", None)
    if not expected or expected["user"] != user.id or expected["expires"] < datetime.now(UTC).timestamp() \
            or not secrets.compare_digest(state, expected["state"]):
        raise HTTPException(400, "The Amazon Ads authorisation expired or isn't this one: start again from Connected accounts.")
    if error or not code:
        flash(request, "Amazon Ads wasn't connected (cancelled on Amazon).", "error")
        return RedirectResponse(BACK, 303)
    try:
        amazon_ads.connect(db, code, user.name or user.email)
        db.commit()
    except amazon_ads.AdsError as exc:
        db.rollback()
        flash(request, f"Amazon Ads wasn't connected: {exc}", "error")
        return RedirectResponse(BACK, 303)
    pnl.clear_cache()
    flash(request, "Amazon Ads connected. Check the UK and France profiles; the reports load on the next sync.")
    return RedirectResponse(BACK, 303)


@router.post("/profiles")
def profiles(request: Request, uk: int = Form(0), fr: int = Form(0), db: Session = Depends(get_db), user: User = Depends(manage)):
    amazon_ads.choose_profiles(db, {"UK": uk or None, "FR": fr or None})
    conn = amazon_ads.connection(db)
    if conn is not None:
        conn.updated_at = datetime.now(UTC)  # Profit & Loss: the figures change
    db.commit()
    pnl.clear_cache()
    flash(request, "Amazon Ads profiles saved.")
    return RedirectResponse(BACK, 303)


@router.post("/disconnect")
def disconnect(request: Request, db: Session = Depends(get_db), user: User = Depends(manage)):
    amazon_ads.disconnect(db)
    db.commit()
    pnl.clear_cache()
    flash(request, "Amazon Ads disconnected. Its reports are kept; Profit & Loss estimates ad spend per SKU again.")
    return RedirectResponse(BACK, 303)


@router.post("/sync")
def sync_now(request: Request, db: Session = Depends(get_db), user: User = Depends(manage)):
    try:
        manual_sync.request(db, "sync_amazon_ads", user)
        db.commit()
        flash(request, "Amazon Ads sync queued: it takes a few minutes (Amazon prepares each report).")
    except manual_sync.ManualSyncError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(BACK, 303)
