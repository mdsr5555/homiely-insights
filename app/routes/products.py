"""Product page: the product's variants, each with its stock per marketplace."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Product, Sku
from app.services.products import resolve
from app.services.stock import (
    build_variants,
    latest_stock,
    shared_fnskus,
    total_by_marketplace,
    visible,
)
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])


@router.get("/products/{slug}")
def product_page(slug: str, request: Request, db: Session = Depends(get_db)):
    product = db.scalar(select(Product).where(Product.slug == slug))
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if product.merged_into_id:
        # Old links to a merged product go to the product it was merged into.
        by_id = {p.id: p for p in db.scalars(select(Product))}
        return RedirectResponse(f"/products/{resolve(product, by_id).slug}", status_code=303)

    skus = db.scalars(
        select(Sku).where(Sku.product_id == product.id, Sku.is_parent.is_(False))
    ).all()
    rows = latest_stock(db, [s.id for s in skus])
    return templates.TemplateResponse(
        request,
        "product.html",
        {
            "product": product,
            "variants": build_variants(skus, rows),
            "totals": visible(total_by_marketplace(rows)),
            "shared": shared_fnskus(db),
        },
    )
