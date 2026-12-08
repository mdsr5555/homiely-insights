"""Settings: company profile, logo, backups and sync status (users: Access Management)."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.config import get_settings
from app.db import get_db
from app.models import SyncRun, User
from app.services import manual_sync
from app.services.accounts import can
from app.services.backups import status as backup_status
from app.services.company import FIELDS as COMPANY_FIELDS
from app.services.company import get_profile, missing_labels, save_profile
from app.services.logo import MAX_LOGO_BYTES, LogoError, logo_url, remove_logo, save_logo
from app.services.sales import sales_history_start
from app.templating import flash, templates

router = APIRouter(prefix="/settings")
MANAGE = [Depends(require("settings.manage"))]


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not can(user, "settings.manage"):
        # Users moved to Access Management: old links to Settings (#users) end up there.
        if can(user, "users.manage"):
            return RedirectResponse("/access/users", status_code=303)
        raise HTTPException(status_code=403, detail="Not allowed")
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "logo": logo_url(),
            "sync_runs": db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all(),
            "manual_jobs": manual_sync.AMAZON_JOBS, "manual_labels": manual_sync.JOBS,
            "manual_syncs": manual_sync.recent(db),
            "manual_waits": {job: manual_sync.amazon_wait(db, job) for job in manual_sync.AMAZON_JOBS},
            "manual_busy": manual_sync.busy(db),
            "manual_minutes": get_settings().manual_sync_min_minutes,
            "sales_history_start": sales_history_start(db),
            "company": get_profile(db),
            "company_fields": COMPANY_FIELDS,
            "backups": backup_status() if can(request.state.user, "backups.view") else None,
        },
    )


class CompanyForm:
    def __init__(
        self,
        legal_name: str = Form(""), trading_name: str = Form(""), company_number: str = Form(""),
        vat_number: str = Form(""), eori_number: str = Form(""), address: str = Form(""), city: str = Form(""), postcode: str = Form(""),
        country: str = Form(""), email: str = Form(""), phone: str = Form(""), website: str = Form(""),
        signatory_name: str = Form(""), signatory_title: str = Form(""),
        vat_form: str = Form(""), vat_registered: str = Form(""), vat_rate_uk: str = Form("20"), vat_rate_fr: str = Form("20"),
    ):
        self.values = {
            "legal_name": legal_name, "trading_name": trading_name, "company_number": company_number,
            "vat_number": vat_number, "eori_number": eori_number, "address": address, "city": city, "postcode": postcode,
            "country": country, "email": email, "phone": phone, "website": website,
            "signatory_name": signatory_name, "signatory_title": signatory_title,
            "vat_form": vat_form, "vat_registered": vat_registered, "vat_rate_uk": vat_rate_uk, "vat_rate_fr": vat_rate_fr,
        }


@router.post("/company", dependencies=MANAGE)
def save_company(
    request: Request,
    form: CompanyForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("company.edit")),
):
    """Super admins only: our details for purchase agreements."""
    try:
        profile = save_profile(db, form.values)
    except ValueError as exc:
        flash(request, str(exc), "error")
    else:
        missing = missing_labels(profile)
        flash(request, "Company profile saved." + (f" Still missing for agreements: {', '.join(missing)}." if missing else ""))
    return RedirectResponse("/settings#company", status_code=303)


@router.get("/agreement-terms", dependencies=[Depends(require("templates.view"))])
@router.post("/agreement-terms", dependencies=[Depends(require("templates.view"))])
def agreement_terms_moved():
    """Agreement terms moved to Templates (account menu)."""
    return RedirectResponse("/templates", status_code=303)


@router.post("/logo", dependencies=MANAGE)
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


@router.post("/manual-syncs/{job}", dependencies=MANAGE)
def manual_sync_request(job: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """A Sync button: queue that Amazon sync for the worker (one at a time, rate-limited)."""
    try:
        row = manual_sync.request(db, job, user)
        db.commit()
    except manual_sync.ManualSyncError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"{manual_sync.AMAZON_JOBS[row.job]} sync queued: it starts within 15 seconds. This page shows its progress.")
    return RedirectResponse("/settings#sync", status_code=303)


@router.post("/logo/remove", dependencies=MANAGE)
def delete_logo(request: Request):
    remove_logo()
    flash(request, "Logo removed. The top bar shows the name instead.")
    return RedirectResponse("/settings#logo", status_code=303)
