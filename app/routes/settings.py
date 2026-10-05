"""Settings: logo, users and sync status."""
from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import ROLE_LABELS, ROLES, SyncRun, User
from app.services.logo import MAX_LOGO_BYTES, LogoError, logo_url, remove_logo, save_logo
from app.services.sales import sales_history_start
from app.templating import flash, templates

# Admins and super admins only; inventory managers get "not allowed".
router = APIRouter(prefix="/settings", dependencies=[Depends(require("settings"))])

ROLE_HELP = {
    "super_admin": "Everything, including managing other super admins.",
    "admin": "Everything except managing super admins.",
    "inventory_manager": "Can view everything except Settings and Suppliers, start new orders, and fill in and submit orders assigned to them.",
}


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "logo": logo_url(),
            "users": db.scalars(select(User).order_by(User.is_active.desc(), User.name, User.email)).all(),
            "roles": ROLES,
            "role_labels": ROLE_LABELS,
            "role_help": ROLE_HELP,
            "sync_runs": db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all(),
            "sales_history_start": sales_history_start(db),
        },
    )


@router.post("/logo")
def upload_logo(request: Request, logo: UploadFile = File(...)):
    # Read one byte more than allowed, to tell "too big" apart without reading it all.
    data = logo.file.read(MAX_LOGO_BYTES + 1)
    try:
        save_logo(logo.filename or "", data)
    except LogoError as exc:
        flash(request, str(exc), "error")
    else:
        flash(request, "Logo updated.")
    return RedirectResponse("/settings#logo", status_code=303)


@router.post("/logo/remove")
def delete_logo(request: Request):
    remove_logo()
    flash(request, "Logo removed. The top bar shows the name instead.")
    return RedirectResponse("/settings#logo", status_code=303)
