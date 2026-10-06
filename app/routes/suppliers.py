"""Suppliers: one master list of goods suppliers and freight forwarders.

Every role can view, add and edit suppliers, and add and rename supplier tags (goods suppliers
only, usually the products they make). Super admins and admins can deactivate suppliers; only
super admins can delete one (and only if no order or shipment uses it, otherwise deactivate
it so old orders keep pointing at it) or delete a tag. The server enforces all of this.
"""
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, require
from app.db import get_db
from app.models import SUPPLIER_TYPES, Supplier, SupplierTag, User
from app.services import idempotency
from app.services.orders import supplier_in_use, supplier_used_anywhere
from app.services.supplier_tags import TagError, delete_tag, rename_tag, set_tags, tags_with_counts
from app.templating import flash, templates

router = APIRouter(prefix="/suppliers", dependencies=[Depends(require("suppliers"))])

TEXT_FIELDS = ("name", "company", "address", "city", "country", "contact_person", "email", "phone", "website", "notes")
# Column sizes (models.Supplier); anything not listed is 200.
MAX_LENGTHS = {"address": 1000, "city": 100, "country": 100, "email": 320, "phone": 100, "website": 500, "notes": 5000}
SORTS = {"name": "Name (A–Z)", "recent": "Recently added"}


@router.get("")
def suppliers_page(
    request: Request,
    q: str = "",
    type: str = "",
    show: str = "active",
    tag: list[int] = Query([]),
    sort: str = "name",
    db: Session = Depends(get_db),
):
    stmt = select(Supplier).options(selectinload(Supplier.tags))
    if sort == "recent":
        stmt = stmt.order_by(Supplier.active.desc(), Supplier.created_at.desc(), Supplier.id.desc())
    else:
        sort = "name"
        stmt = stmt.order_by(Supplier.active.desc(), Supplier.name)
    if type in SUPPLIER_TYPES:
        stmt = stmt.where(Supplier.type == type)
    if show == "active":
        stmt = stmt.where(Supplier.active.is_(True))
    if tag:  # any of the chosen tags
        stmt = stmt.where(Supplier.tags.any(SupplierTag.id.in_(tag)))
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
        {
            "suppliers": db.scalars(stmt).all(), "q": q, "type": type, "show": show, "types": SUPPLIER_TYPES,
            "tag_ids": tag, "sort": sort, "sorts": SORTS, "tags": tags_with_counts(db),
        },
    )


def _form_page(request: Request, db: Session, supplier: Supplier | None, error: str | None = None, values: dict | None = None):
    return templates.TemplateResponse(
        request,
        "supplier_form.html",
        {
            "supplier": supplier,
            "v": values or {},
            "error": error,
            "types": SUPPLIER_TYPES,
            # For the tag field's suggestions.
            "all_tags": [t.name for t, _ in tags_with_counts(db)],
            "timeline": sorted(supplier.activity, key=lambda a: a.id, reverse=True) if supplier else [],
        },
        status_code=400 if error else 200,
    )


@router.get("/new")
def new_supplier_page(request: Request, type: str = "goods", db: Session = Depends(get_db)):
    return _form_page(request, db, None, values={"type": type if type in SUPPLIER_TYPES else "goods", "active": True, "tags": []})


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
        tags: list[str] = Form([]),  # tag names (new ones are made); goods suppliers only
        form_token: str = Form(""),
    ):
        self.values = {
            "type": type, "name": name, "company": company, "address": address, "city": city,
            "country": country, "contact_person": contact_person, "email": email, "phone": phone,
            "website": website, "notes": notes, "tags": [t for t in tags if t.strip()],
        }
        self.token = form_token


@router.post("/new")
def create_supplier(
    request: Request, f: SupplierForm = Depends(), db: Session = Depends(get_db), user: User = Depends(current_user)
):
    if (again := idempotency.claim(db, f.token, user, "supplier:new")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    form = dict(f.values)
    supplier = Supplier(active=True)
    try:
        _apply(supplier, form)
        db.add(supplier)
        set_tags(db, supplier, form["tags"], user)
    except (ValueError, TagError) as exc:
        db.rollback()
        return _form_page(request, db, None, str(exc), form)
    db.flush()
    flash(request, f"Added {supplier.name}.")
    idempotency.done(db, f.token, "/suppliers")
    return RedirectResponse("/suppliers", status_code=303)


def _get(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")
    return supplier


@router.get("/{supplier_id}/edit")
def edit_supplier_page(supplier_id: int, request: Request, db: Session = Depends(get_db)):
    supplier = _get(db, supplier_id)
    values = {name: getattr(supplier, name) or "" for name in TEXT_FIELDS}
    values.update(type=supplier.type, active=supplier.active, tags=[t.name for t in supplier.tags])
    return _form_page(request, db, supplier, values=values)


@router.post("/{supplier_id}/edit")
def edit_supplier(
    supplier_id: int, request: Request, f: SupplierForm = Depends(), db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if (again := idempotency.claim(db, f.token, user, "supplier:edit")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    supplier = _get(db, supplier_id)
    form = dict(f.values)
    try:
        _apply(supplier, form)
        set_tags(db, supplier, form["tags"], user)
    except (ValueError, TagError) as exc:
        db.rollback()
        return _form_page(request, db, db.get(Supplier, supplier_id), str(exc), form)
    flash(request, f"Saved {supplier.name}.")
    idempotency.done(db, f.token, "/suppliers")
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


# ---------------------------------------------------------------- tags


def _get_tag(db: Session, tag_id: int) -> SupplierTag:
    tag = db.get(SupplierTag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Tag not found")
    return tag


@router.post("/tags/{tag_id}/rename")
def rename_supplier_tag(
    tag_id: int, request: Request, name: str = Form(""), db: Session = Depends(get_db), user: User = Depends(current_user)
):
    """Everyone who can edit suppliers: rename a tag (on every supplier that has it)."""
    tag = _get_tag(db, tag_id)
    try:
        old = rename_tag(db, tag, name, user)
    except TagError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"Renamed the tag \"{old}\" to \"{tag.name}\".")
    return RedirectResponse("/suppliers#tags", status_code=303)


@router.post("/tags/{tag_id}/delete")
def delete_supplier_tag(
    tag_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("delete_supplier_tags"))
):
    """Super admins: delete a tag. It's taken off its suppliers, which stay."""
    tag = _get_tag(db, tag_id)
    name = tag.name
    count = delete_tag(db, tag, user)
    flash(request, f"Deleted the tag \"{name}\"" + (f" and took it off {count} supplier{'s' if count != 1 else ''}." if count else "."))
    return RedirectResponse("/suppliers#tags", status_code=303)
