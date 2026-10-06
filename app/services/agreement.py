"""The purchase agreement PDF for an order (PLAN.md section 9).

The wording and layout live in app/templates/agreement.html (plain HTML and CSS), so they
can be edited without touching code. WeasyPrint turns it into a PDF.
"""
import base64
from datetime import date

from app.models import INCOTERMS, CompanyProfile, PurchaseOrder
from app.services.logo import find_logo
from app.services.sales import local_today
from app.templating import templates

LOGO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def _logo_data_uri() -> str | None:
    """The uploaded logo, embedded in the page (the PDF can't fetch it from the site)."""
    path = find_logo()
    if path is None:
        return None
    kind = LOGO_TYPES.get(path.suffix.lower())
    if kind is None:
        return None
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"


def agreement_html(order: PurchaseOrder, company: CompanyProfile | None = None, today: date | None = None) -> str:
    return templates.env.get_template("agreement.html").render(
        order=order,
        supplier=order.supplier,
        company=company or CompanyProfile(),
        incoterms=INCOTERMS,
        logo=_logo_data_uri(),
        today=today or local_today(),
    )


def agreement_pdf(order: PurchaseOrder, company: CompanyProfile | None = None) -> bytes:
    # Imported here: WeasyPrint is heavy and only needed for this one download.
    from weasyprint import HTML

    return HTML(string=agreement_html(order, company)).write_pdf()
