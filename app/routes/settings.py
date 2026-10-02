"""Settings: products, assigning SKUs to products, users and sync status."""
import re
from collections.abc import Sequence

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Product, Sku, SyncRun, User
from app.services.stock import Variant, base_sku, build_variants
from app.templating import flash, templates

router = APIRouter(prefix="/settings", dependencies=[Depends(current_user)])


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "product"


def suggest_product(seller_sku: str, products: Sequence[Product]) -> Product | None:
    """The product whose SKU prefix matches this SKU (longest prefix wins).

    'GE' matches 'GE-10M-BK-N40-S1' and 'GE - Fr' style SKUs, but not 'GEL-...'.
    """
    code = base_sku(seller_sku).upper()
    best: Product | None = None
    for product in products:
        prefix = (product.sku_prefix or "").strip().upper()
        if not prefix:
            continue
        if code == prefix or code.startswith(prefix if prefix.endswith("-") else prefix + "-"):
            if best is None or len(prefix) > len(best.sku_prefix.strip()):
                best = product
    return best


def _variant_product_id(variant: Variant) -> int | None | str:
    ids = {s.product_id for s in variant.skus}
    return ids.pop() if len(ids) == 1 else "mixed"


def _unique_slug(db: Session, name: str, exclude_id: int | None = None) -> str:
    base = slugify(name)
    slug, n = base, 2
    while True:
        clash = db.scalar(select(Product).where(Product.slug == slug))
        if clash is None or clash.id == exclude_id:
            return slug
        slug, n = f"{base}-{n}", n + 1


def _clean_product_form(
    name: str, lead_time_days: int, safety_days: int, target_cover_days: int
) -> str | None:
    """An error message, or None if the form is fine."""
    if not name.strip():
        return "Product name is required."
    if min(lead_time_days, safety_days, target_cover_days) < 0:
        return "Days can't be negative."
    if max(lead_time_days, safety_days, target_cover_days) > 1000:
        return "Days must be under 1,000."
    return None


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    products = db.scalars(select(Product).order_by(Product.active.desc(), Product.name)).all()
    variants = build_variants(db.scalars(select(Sku)).all(), [])
    assign_rows = [
        {
            "variant": v,
            "current": _variant_product_id(v),
            "suggested": suggest_product(v.skus[0].seller_sku, [p for p in products if p.active]),
        }
        for v in variants
    ]
    # Unassigned first, so they're easy to find.
    assign_rows.sort(key=lambda r: r["current"] is not None and r["current"] != "mixed")
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "products": products,
            "assign_rows": assign_rows,
            "suggestable": sum(
                1 for r in assign_rows if r["current"] is None and r["suggested"] is not None
            ),
            "users": db.scalars(select(User).order_by(User.email)).all(),
            "sync_runs": db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all(),
        },
    )


@router.post("/products")
def create_product(
    request: Request,
    name: str = Form(...),
    sku_prefix: str = Form(""),
    lead_time_days: int = Form(60),
    safety_days: int = Form(14),
    target_cover_days: int = Form(90),
    notes: str = Form(""),
    db: Session = Depends(get_db),
):
    error = _clean_product_form(name, lead_time_days, safety_days, target_cover_days)
    if error:
        flash(request, error, "error")
        return RedirectResponse("/settings#products", status_code=303)
    db.add(
        Product(
            name=name.strip(),
            slug=_unique_slug(db, name),
            sku_prefix=sku_prefix.strip() or None,
            lead_time_days=lead_time_days,
            safety_days=safety_days,
            target_cover_days=target_cover_days,
            notes=notes.strip() or None,
        )
    )
    flash(request, f"Added {name.strip()}.")
    return RedirectResponse("/settings#assign", status_code=303)


@router.get("/products/{product_id}")
def edit_product_page(product_id: int, request: Request, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return templates.TemplateResponse(request, "product_edit.html", {"product": product})


@router.post("/products/{product_id}")
def edit_product(
    product_id: int,
    request: Request,
    name: str = Form(...),
    sku_prefix: str = Form(""),
    lead_time_days: int = Form(...),
    safety_days: int = Form(...),
    target_cover_days: int = Form(...),
    notes: str = Form(""),
    active: bool = Form(False),
    db: Session = Depends(get_db),
):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    error = _clean_product_form(name, lead_time_days, safety_days, target_cover_days)
    if error:
        flash(request, error, "error")
        return RedirectResponse(f"/settings/products/{product_id}", status_code=303)
    if name.strip() != product.name:
        product.slug = _unique_slug(db, name, exclude_id=product.id)
    product.name = name.strip()
    product.sku_prefix = sku_prefix.strip() or None
    product.lead_time_days = lead_time_days
    product.safety_days = safety_days
    product.target_cover_days = target_cover_days
    product.notes = notes.strip() or None
    product.active = active
    flash(request, f"Saved {product.name}.")
    return RedirectResponse("/settings#products", status_code=303)


def _assign(db: Session, sku_ids: Sequence[int], product_id: int | None) -> None:
    db.execute(update(Sku).where(Sku.id.in_(sku_ids)).values(product_id=product_id))


@router.post("/assign")
def assign_variant(
    request: Request,
    sku_ids: list[int] = Form(...),
    product_id: str = Form(""),
    db: Session = Depends(get_db),
):
    product = db.get(Product, int(product_id)) if product_id else None
    if product_id and product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    _assign(db, sku_ids, product.id if product else None)
    flash(request, f"Assigned to {product.name}." if product else "Unassigned.")
    return RedirectResponse("/settings#assign", status_code=303)


@router.post("/assign-suggested")
def assign_all_suggested(request: Request, db: Session = Depends(get_db)):
    products = db.scalars(select(Product).where(Product.active)).all()
    unassigned = db.scalars(select(Sku).where(Sku.product_id.is_(None))).all()
    count = 0
    for variant in build_variants(unassigned, []):
        product = suggest_product(variant.skus[0].seller_sku, products)
        if product:
            _assign(db, [s.id for s in variant.skus], product.id)
            count += 1
    flash(request, f"Assigned {count} variant{'s' if count != 1 else ''}.")
    return RedirectResponse("/settings#assign", status_code=303)
