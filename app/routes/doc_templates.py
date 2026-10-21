"""Templates (user menu): Agreements (Supplier, Supplier (DDP), Freight Forwarder) and HR letters (app/hr/letters.py).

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
from app.services import agreement, ddp_terms, documents, freight_terms, template_samples
from app.services.company import get_profile
from app.templating import flash, templates

router = APIRouter(prefix="/templates", dependencies=[Depends(require("templates.view"))])

# kind -> (name, its clauses' titles, how to build its sample)
KINDS = {
    "supplier": ("Supplier Agreement", {key: title for key, (title, _) in agreement.TERMS.items()},
                 template_samples.supplier_agreement),
    "ddp": ("Supplier Agreement (DDP)", {key: title for key, (title, _) in ddp_terms.TERMS.items()},
            template_samples.ddp_supplier_agreement),
    "freight": ("Freight Forwarder Agreement", {key: title for key, (title, _) in freight_terms.TERMS.items()},
                template_samples.freight_forwarder_agreement),
}
NOTES = {
    "supplier": "Used for EXW and FOB orders. Only the shipping clause for the order's incoterm appears in an agreement.",
    "ddp": ("Used for DDP orders: the Supplier manufactures and delivers, duty paid. Only the importer-of-record clause for the "
            "order's choice appears, in place of {importer}. {origin} becomes the supplier's country (e.g. \"China\"); "
            "{eori} our EORI number from the Company profile."),
    "freight": "Used for every shipment's agreement with its freight forwarder. {route} becomes e.g. \"China to the UK and France\".",
}


def _kind(kind: str):
    if kind not in KINDS:
        raise HTTPException(status_code=404)
    return KINDS[kind]


@router.get("")
def templates_page(request: Request, db: Session = Depends(get_db)):
    terms = agreement.current_terms(db)
    from app.hr import letters

    hr_letters = [(key, letters.current(db, key), letters.history(db, key)) for key in letters.TEMPLATES]
    return templates.TemplateResponse(request, "templates.html", {
        "terms": terms,
        "kinds": [(kind, name, titles, NOTES[kind], agreement.history(db, titles)) for kind, (name, titles, _) in KINDS.items()],
        "hr_letters": hr_letters, "hr_placeholders": " ".join("{" + p + "}" for p in letters.PLACEHOLDERS),
    })


@router.post("/letters/{key}")
async def save_letter_template(key: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require("templates.edit"))):
    """Super admins: save an HR letter template (app/hr/letters.py) as a new version."""
    from app.hr import letters

    form = await request.form()
    try:
        saved = letters.save_template(db, key, str(form.get("body", "")), str(form.get("salary_sentence", "")), user)
        db.commit()
    except letters.LetterError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"Saved the {saved.title} as version {saved.version}.")
    return RedirectResponse(f"/templates#letter-{key}", status_code=303)


@router.post("/letters/{key}/preview")
async def preview_letter_template(key: str, request: Request, db: Session = Depends(get_db)):
    """A sample letter (Alex Sample) from the text in the form, saved or not."""
    from app.hr import letters

    if key not in letters.TEMPLATES:
        raise HTTPException(status_code=404)
    form = await request.form()
    try:
        body = letters._check(str(form.get("body", "")), "Letter")
        salary = letters._check(str(form.get("salary_sentence", "")), "Salary sentence")
        template = letters.Template(key, letters.TEMPLATES[key][0], body, salary, letters.current(db, key).version)
        doc = letters.compose(db, letters.sample_employee(), key, True, "Sample Bank plc\n1 High Street\nLondon EC1A 1AA",
                              "a mortgage application", "HR-LTR-SAMPLE", template)
    except letters.LetterError as exc:
        return HTMLResponse(f"<p>{escape(str(exc))}</p>", status_code=400)
    if request.query_params.get("format") == "html":
        return HTMLResponse(letters.html(doc))
    try:
        return Response(letters.pdf(doc), media_type="application/pdf", headers={"Cache-Control": "no-store"})
    except OSError:
        return HTMLResponse(letters.html(doc))


@router.post("/{kind}")
async def save_template(kind: str, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require("templates.edit"))):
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
