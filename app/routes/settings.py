"""Settings: company profile and logo (users: Access Management; backups and syncs: Connected accounts)."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.db import get_db
from app.models import User
from app.services.accounts import can
from app.services.company import FIELDS as COMPANY_FIELDS
from app.services.company import get_profile, missing_labels, save_profile
from app.services.logo import MAX_LOGO_BYTES, LogoError, logo_url, remove_logo, save_logo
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
    extra = {}
    if can(user, "support.autonomy"):  # Support autonomy: the owner's levels (app/support, its own module)
        from app.support.routes import autonomy_context

        extra = autonomy_context(db)
    if can(user, "support.connector"):  # Claude connector: its approvals, with Revoke (app/support/connector)
        from app.support.connector.routes import connector_context

        extra |= connector_context(db)
    if can(user, "expenses.connector"):  # Expenses connector: its approvals, with Revoke (app/expenses/connector)
        from app.expenses.connector.routes import connector_context as expense_connector_context

        extra |= expense_connector_context(db)
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "logo": logo_url(),
            "company": get_profile(db),
            "company_fields": COMPANY_FIELDS,
            **extra,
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
def manual_sync_moved():
    """The Sync buttons moved to Connected accounts (v0.9.2): an old form there."""
    return RedirectResponse("/accounts/amazon", status_code=303)


@router.post("/logo/remove", dependencies=MANAGE)
def delete_logo(request: Request):
    remove_logo()
    flash(request, "Logo removed. The top bar shows the name instead.")
    return RedirectResponse("/settings#logo", status_code=303)
