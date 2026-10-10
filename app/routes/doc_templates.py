"""Templates (user menu): the Supplier Agreement and the Freight Forwarder Agreement.

Each template has its editable standard clauses, its version history (who changed which
clauses, when, with the old and new wording) and a Preview that renders a sample PDF from the
text in the form, saved or not. Super admins edit; admins view and preview.
"""
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import User
from app.services import agreement, documents, freight_terms, template_samples
from app.services.accounts import can
from app.services.company import get_profile
from app.templating import flash, templates

router = APIRouter(prefix="/templates", dependencies=[Depends(require("templates"))])

# kind -> (name, its clauses' titles, how to build its sample)
KINDS = {
    "supplier": ("Supplier Agreement", {key: title for key, (title, _) in agreement.TERMS.items()},
                 template_samples.supplier_agreement),
    "freight": ("Freight Forwarder Agreement", {key: title for key, (title, _) in freight_terms.TERMS.items()},
                template_samples.freight_forwarder_agreement),
}
NOTES = {
    "supplier": "Used for EXW and FOB orders. Only the shipping clause for the order's incoterm appears in an agreement.",
    "freight": "Used for every shipment's agreement with its freight forwarder. {route} becomes e.g. \"China to the UK and France\".",
}


def _kind(kind: str):
    if kind not in KINDS:
        raise HTTPException(status_code=404)
    return KINDS[kind]


@router.get("")
def templates_page(request: Request, db: Session = Depends(get_db)):
    terms = agreement.current_terms(db)
    hr_letters = None
    if can(request.state.user, "hr_letters"):  # the HR module's letter templates (app/hr/letters.py)
        from app.hr import letters

        hr_letters = [(key, letters.current(db, key), letters.history(db, key)) for key in letters.TEMPLATES]
    return templates.TemplateResponse(request, "templates.html", {
        "terms": terms,
        "kinds": [(kind, name, titles, NOTES[kind], agreement.history(db, titles)) for kind, (name, titles, _) in KINDS.items()],
        "hr_letters": hr_letters, "hr_placeholders": "{name} {first_name} {job_title} {department} {start_date} {end_date} "
        "{contract_type} {hours_per_week} {salary} {company} {purpose_sentence} {leaving_reason} {employee_number}",
    })


@router.post("/{kind}")
async def save_template(kind: str, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require("agreement_terms"))):
    """Super admins: save this template's clauses as a new version (the other's stay as they are)."""
    name, titles, _ = _kind(kind)
    form = await request.form()
    try:
        terms = agreement.save_terms(db, {key: str(form.get(key, "")) for key in titles if key in form}, user.name or user.email)
    except agreement.AgreementError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"Saved the {name} as version {terms.version}. New agreements use it; ones already made keep theirs.")
    return RedirectResponse(f"/templates#{kind}", status_code=303)


@router.post("/{kind}/preview")
async def preview_template(kind: str, request: Request, db: Session = Depends(get_db)):
    """A sample agreement from the clauses in the form (saved or not), as a PDF; as the
    printable page if PDFs can't be made here (or ?format=html)."""
    name, titles, sample = _kind(kind)
    form = await request.form()
    current = agreement.current_terms(db)
    try:
        clauses = agreement.clean_terms(db, {key: str(form.get(key, "")) for key in titles if key in form})
    except agreement.AgreementError as exc:
        return HTMLResponse(f"<p>Can't preview: {escape(str(exc))}</p>", status_code=400)
    doc = sample(get_profile(db), agreement.Terms(current.version, clauses))
    if request.query_params.get("format") != "html":
        try:
            content = agreement.pdf(doc)
        except Exception as exc:
            documents.failure(exc, "pdf", f"template-preview-{kind}")
        else:
            return Response(content, media_type="application/pdf", headers={
                "Content-Disposition": f'inline; filename="{name} preview.pdf"', "Cache-Control": "no-store"})
    return HTMLResponse(agreement.html(doc), headers={"Cache-Control": "no-store"})
