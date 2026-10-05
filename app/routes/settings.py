"""Settings: logo, users and sync status."""
from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import SyncRun, User
from app.services.logo import MAX_LOGO_BYTES, LogoError, logo_url, remove_logo, save_logo
from app.templating import flash, templates

router = APIRouter(prefix="/settings", dependencies=[Depends(current_user)])


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "logo": logo_url(),
            "users": db.scalars(select(User).order_by(User.email)).all(),
            "sync_runs": db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all(),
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
