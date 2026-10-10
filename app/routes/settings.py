"""Settings: company profile, logo, users and sync status."""
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import ROLE_LABELS, ROLES, SyncRun, User
from app.services import agreement, freight_terms
from app.services.accounts import can
from app.services.backups import status as backup_status
from app.services.company import FIELDS as COMPANY_FIELDS
from app.services.company import get_profile, missing_labels, save_profile
from app.services.logo import MAX_LOGO_BYTES, LogoError, logo_url, remove_logo, save_logo
from app.services.sales import sales_history_start
from app.templating import flash, templates

# Admins and super admins only; inventory managers get "not allowed".
router = APIRouter(prefix="/settings", dependencies=[Depends(require("settings"))])

ROLE_HELP = {
    "super_admin": "Everything, including managing other super admins.",
    "admin": "Everything except managing super admins.",
    "inventory_manager": "Can view everything except Settings, run orders and shipments, and add and edit suppliers and tags.",
    "read_only": "Can view Overview, Stock, Shipments, Orders, Returns, Products, Suppliers and Tags. Can't change anything, and no Settings.",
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
            "company": get_profile(db),
            "company_fields": COMPANY_FIELDS,
            "backups": backup_status() if can(request.state.user, "backups") else None,
            "terms": agreement.current_terms(db),
            "term_groups": [
                ("Supplier Agreement", {key: title for key, (title, _) in agreement.TERMS.items()}),
                ("Freight Forwarding Service Agreement", {key: title for key, (title, _) in freight_terms.TERMS.items()}),
            ],
        },
    )


class CompanyForm:
    def __init__(
        self,
        legal_name: str = Form(""), trading_name: str = Form(""), company_number: str = Form(""),
        vat_number: str = Form(""), address: str = Form(""), city: str = Form(""), postcode: str = Form(""),
        country: str = Form(""), email: str = Form(""), phone: str = Form(""), website: str = Form(""),
        signatory_name: str = Form(""), signatory_title: str = Form(""),
    ):
        self.values = {
            "legal_name": legal_name, "trading_name": trading_name, "company_number": company_number,
            "vat_number": vat_number, "address": address, "city": city, "postcode": postcode,
            "country": country, "email": email, "phone": phone, "website": website,
            "signatory_name": signatory_name, "signatory_title": signatory_title,
        }


@router.post("/company")
def save_company(
    request: Request,
    form: CompanyForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("company_profile")),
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


@router.post("/agreement-terms")
async def save_agreement_terms(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require("agreement_terms"))
):
    """Super admins: save the Supplier Agreement's standard clauses as a new version."""
    form = await request.form()
    try:
        terms = agreement.save_terms(db, {key: str(form.get(key, "")) for key in agreement.ALL_TERMS if key in form}, user.name or user.email)
    except agreement.AgreementError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"Saved the agreement terms as version {terms.version}. New agreements use them; ones already made keep theirs.")
    return RedirectResponse("/settings#agreement-terms", status_code=303)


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
