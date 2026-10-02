"""Settings: products (rename, days, notes, merge), users and sync status.

Products are created automatically from Amazon's parent ASINs (see services/products.py).
"""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Product, SyncRun, User
from app.routes.overview import child_skus, shown_products
from app.services.products import NAME_MAX, merge_products, unique_slug
from app.templating import flash, templates

router = APIRouter(prefix="/settings", dependencies=[Depends(current_user)])

MAX_DAYS = 1000


def _get_shown_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None or product.merged_into_id is not None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    skus = child_skus(db)
    sku_counts: dict[int, int] = {}
    for sku in skus:
        if sku.product_id:
            sku_counts[sku.product_id] = sku_counts.get(sku.product_id, 0) + 1

    merged_away: dict[int, list[Product]] = {}
    for p in db.scalars(select(Product).where(Product.merged_into_id.is_not(None))):
        merged_away.setdefault(p.merged_into_id, []).append(p)

    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "products": shown_products(db),
            "sku_counts": sku_counts,
            "merged_away": merged_away,
            "unlinked": sorted(
                (s for s in skus if s.product_id is None), key=lambda s: s.seller_sku
            ),
            "users": db.scalars(select(User).order_by(User.email)).all(),
            "sync_runs": db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all(),
        },
    )


@router.get("/products/{product_id}")
def edit_product_page(product_id: int, request: Request, db: Session = Depends(get_db)):
    product = _get_shown_product(db, product_id)
    others = [p for p in shown_products(db) if p.id != product.id]
    return templates.TemplateResponse(
        request, "product_edit.html", {"product": product, "others": others}
    )


@router.post("/products/{product_id}")
def edit_product(
    product_id: int,
    request: Request,
    name: str = Form(...),
    lead_time_days: int = Form(...),
    safety_days: int = Form(...),
    target_cover_days: int = Form(...),
    notes: str = Form(""),
    db: Session = Depends(get_db),
):
    product = _get_shown_product(db, product_id)
    days = (lead_time_days, safety_days, target_cover_days)
    if not name.strip():
        error = "Product name is required."
    elif min(days) < 0 or max(days) > MAX_DAYS:
        error = f"Days must be between 0 and {MAX_DAYS:,}."
    else:
        error = None
    if error:
        flash(request, error, "error")
        return RedirectResponse(f"/settings/products/{product_id}", status_code=303)

    name = name.strip()[:NAME_MAX]
    if name != product.name:
        product.slug = unique_slug(db, name, exclude_id=product.id)
    product.name = name
    product.lead_time_days = lead_time_days
    product.safety_days = safety_days
    product.target_cover_days = target_cover_days
    product.notes = notes.strip() or None
    flash(request, f"Saved {product.name}.")
    return RedirectResponse("/settings#products", status_code=303)


@router.post("/products/{product_id}/merge")
def merge_product(
    product_id: int,
    request: Request,
    target_id: int = Form(...),
    db: Session = Depends(get_db),
):
    source = _get_shown_product(db, product_id)
    target = _get_shown_product(db, target_id)
    try:
        merge_products(db, source, target)
    except ValueError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/settings/products/{product_id}", status_code=303)
    flash(request, f"Merged {source.name} into {target.name}.")
    return RedirectResponse(f"/products/{target.slug}", status_code=303)
