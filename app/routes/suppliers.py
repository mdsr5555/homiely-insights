"""Suppliers: one master list of goods suppliers and freight forwarders.

Every role can view, add and edit suppliers. Super admins and admins can deactivate them;
only super admins can delete one, and only if no order or shipment uses it (deactivate it
otherwise, so old orders keep pointing at it). The server enforces all of this.
"""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import CURRENCIES, SUPPLIER_TYPES, Supplier, User
from app.services.orders import supplier_in_use, supplier_used_anywhere
from app.templating import flash, templates

router = APIRouter(prefix="/suppliers", dependencies=[Depends(require("suppliers"))])

TEXT_FIELDS = ("name", "company", "address", "city", "country", "contact_person", "email", "phone", "website", "notes")
# Column sizes (models.Supplier); anything not listed is 200.
MAX_LENGTHS = {"address": 1000, "city": 100, "country": 100, "email": 320, "phone": 100, "website": 500, "notes": 5000}


@router.get("")
def suppliers_page(request: Request, q: str = "", type: str = "", show: str = "active", db: Session = Depends(get_db)):
    stmt = select(Supplier).order_by(Supplier.active.desc(), Supplier.name)
    if type in SUPPLIER_TYPES:
        stmt = stmt.where(Supplier.type == type)
    if show == "active":
        stmt = stmt.where(Supplier.active.is_(True))
    if q.strip():
        like = q.strip()
        stmt = stmt.where(
            or_(
                Supplier.name.icontains(like, autoescape=True),
                Supplier.company.icontains(like, autoescape=True),
                Supplier.contact_person.icontains(like, autoescape=True),
                Supplier.city.icontains(like, autoescape=True),
                Supplier.country.icontains(like, autoescape=True),
            )
        )
    return templates.TemplateResponse(
        request,
        "suppliers.html",
        {"suppliers": db.scalars(stmt).all(), "q": q, "type": type, "show": show, "types": SUPPLIER_TYPES},
    )


def _form_page(request: Request, supplier: Supplier | None, error: str | None = None, values: dict | None = None):
    return templates.TemplateResponse(
        request,
        "supplier_form.html",
        {
            "supplier": supplier,
            "v": values or {},
            "error": error,
            "types": SUPPLIER_TYPES,
            "currencies": CURRENCIES,
        },
        status_code=400 if error else 200,
    )


@router.get("/new")
def new_supplier_page(request: Request, type: str = "goods"):
    return _form_page(request, None, values={"type": type if type in SUPPLIER_TYPES else "goods", "active": True})


def _apply(supplier: Supplier, form: dict) -> None:
    """Check and copy the posted fields onto the supplier. Raises ValueError with a message."""
    if form.get("type") not in SUPPLIER_TYPES:
        raise ValueError("Choose a type: goods supplier or freight forwarder.")
    if not (form.get("name") or "").strip():
        raise ValueError("Please enter a name.")
    for name in TEXT_FIELDS:
        if len((form.get(name) or "").strip()) > MAX_LENGTHS.get(name, 200):
            raise ValueError(f"The {name.replace('_', ' ')} is too long.")
    website = (form.get("website") or "").strip()
    if website and not website.lower().startswith(("http://", "https://")):
        raise ValueError("The website / Alibaba link must start with https:// (or http://).")
    supplier.type = form["type"]
    for name in TEXT_FIELDS:
        value = (form.get(name) or "").strip()
        setattr(supplier, name, value or None)
    if supplier.type == "goods":
        currency = form.get("default_currency") or None
        if currency and currency not in CURRENCIES:
            raise ValueError("Choose a currency.")
        days = (form.get("default_production_days") or "").strip()
        if days and (not days.isdigit() or int(days) > 1000):
            raise ValueError("Production days must be a whole number of days.")
        supplier.default_currency = currency
        supplier.default_production_days = int(days) if days else None
    else:
        supplier.default_currency = None
        supplier.default_production_days = None


class SupplierForm:
    """The supplier form's fields, read by FastAPI (all optional strings; checked in _apply)."""

    def __init__(
        self,
        type: str = Form(""),
        name: str = Form(""),
        company: str = Form(""),
        address: str = Form(""),
        city: str = Form(""),
        country: str = Form(""),
        contact_person: str = Form(""),
        email: str = Form(""),
        phone: str = Form(""),
        website: str = Form(""),
        notes: str = Form(""),
        default_currency: str = Form(""),
        default_production_days: str = Form(""),
    ):
        self.values = {
            "type": type, "name": name, "company": company, "address": address, "city": city,
            "country": country, "contact_person": contact_person, "email": email, "phone": phone,
            "website": website, "notes": notes, "default_currency": default_currency,
            "default_production_days": default_production_days,
        }


@router.post("/new")
def create_supplier(request: Request, f: SupplierForm = Depends(), db: Session = Depends(get_db)):
    form = dict(f.values)
    supplier = Supplier(active=True)
    try:
        _apply(supplier, form)
    except ValueError as exc:
        return _form_page(request, None, str(exc), form)
    db.add(supplier)
    db.flush()
    flash(request, f"Added {supplier.name}.")
    return RedirectResponse("/suppliers", status_code=303)


@router.post("/quick")
def quick_add_supplier(f: SupplierForm = Depends(), db: Session = Depends(get_db)):
    """From the order form's "Add supplier" window: a goods supplier, returned as JSON."""
    form = dict(f.values)
    form["type"] = "goods"
    supplier = Supplier(active=True)
    try:
        _apply(supplier, form)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    db.add(supplier)
    db.flush()
    return {
        "id": supplier.id,
        "name": supplier.name,
        "currency": supplier.default_currency,
        "production_days": supplier.default_production_days,
    }


def _get(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")
    return supplier


@router.get("/{supplier_id}/edit")
def edit_supplier_page(supplier_id: int, request: Request, db: Session = Depends(get_db)):
    supplier = _get(db, supplier_id)
    values = {name: getattr(supplier, name) or "" for name in TEXT_FIELDS}
    values.update(
        type=supplier.type,
        default_currency=supplier.default_currency or "",
        default_production_days=supplier.default_production_days or "",
        active=supplier.active,
    )
    return _form_page(request, supplier, values=values)


@router.post("/{supplier_id}/edit")
def edit_supplier(supplier_id: int, request: Request, f: SupplierForm = Depends(), db: Session = Depends(get_db)):
    supplier = _get(db, supplier_id)
    form = dict(f.values)
    try:
        _apply(supplier, form)
    except ValueError as exc:
        db.rollback()
        return _form_page(request, db.get(Supplier, supplier_id), str(exc), form)
    flash(request, f"Saved {supplier.name}.")
    return RedirectResponse("/suppliers", status_code=303)


@router.post("/{supplier_id}/active")
def set_supplier_active(
    supplier_id: int,
    request: Request,
    active: bool = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require("deactivate_suppliers")),
):
    supplier = _get(db, supplier_id)
    supplier.active = active
    if active:
        flash(request, f"{supplier.name} is active again.")
    elif supplier_in_use(db, supplier.id):
        flash(request, f"Deactivated {supplier.name}. It stays on its existing orders but can't be chosen for new ones.")
    else:
        flash(request, f"Deactivated {supplier.name}.")
    return RedirectResponse("/suppliers", status_code=303)


@router.post("/{supplier_id}/delete")
def delete_supplier(
    supplier_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require("delete_suppliers")),
):
    supplier = _get(db, supplier_id)
    if supplier_used_anywhere(db, supplier.id):
        flash(request, f"{supplier.name} is used by an order or shipment, so it can't be deleted. Deactivate it instead.", "error")
        return RedirectResponse("/suppliers?show=all", status_code=303)
    db.delete(supplier)
    flash(request, f"Deleted {supplier.name}.")
    return RedirectResponse("/suppliers", status_code=303)
