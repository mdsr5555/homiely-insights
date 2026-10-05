"""Settings: global forecast settings, users and sync status."""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import SyncRun, User
from app.services.forecast import (
    HISTORY_MAX_DAYS,
    HISTORY_MIN_DAYS,
    MAX_DAYS,
    get_forecast_settings,
    history_from_form,
    history_to_form,
)
from app.templating import flash, templates

router = APIRouter(prefix="/settings", dependencies=[Depends(current_user)])


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    forecast = get_forecast_settings(db)
    history_value, history_unit = history_to_form(forecast.history_days)
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "forecast": forecast,
            "history_value": history_value,
            "history_unit": history_unit,
            "history_min": HISTORY_MIN_DAYS,
            "history_max": HISTORY_MAX_DAYS,
            "max_days": MAX_DAYS,
            "users": db.scalars(select(User).order_by(User.email)).all(),
            "sync_runs": db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all(),
        },
    )


@router.post("/forecast")
def save_forecast_settings(
    request: Request,
    lead_time_days: int = Form(...),
    safety_days: int = Form(...),
    target_cover_days: int = Form(...),
    history_value: int = Form(...),
    history_unit: str = Form("days"),
    db: Session = Depends(get_db),
):
    try:
        history_days = history_from_form(history_value, history_unit)
    except ValueError:
        history_days = -1

    if min(lead_time_days, safety_days, target_cover_days) < 0 or max(
        lead_time_days, safety_days, target_cover_days
    ) > MAX_DAYS:
        error = f"Lead time, safety stock and target cover must be between 0 and {MAX_DAYS:,} days."
    elif not HISTORY_MIN_DAYS <= history_days <= HISTORY_MAX_DAYS:
        error = (
            f"The history window must be between {HISTORY_MIN_DAYS} days "
            f"and {HISTORY_MAX_DAYS} days (12 months)."
        )
    else:
        error = None
    if error:
        flash(request, error, "error")
        return RedirectResponse("/settings#forecast", status_code=303)

    forecast = get_forecast_settings(db)
    forecast.lead_time_days = lead_time_days
    forecast.safety_days = safety_days
    forecast.target_cover_days = target_cover_days
    forecast.history_days = history_days
    flash(request, "Forecast settings saved.")
    return RedirectResponse("/settings#forecast", status_code=303)
