"""Overview: one card per product with its UK and FR stock."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Product, Sku, SyncRun
from app.services.stock import build_variants, latest_stock, total_by_marketplace, visible
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])


def last_sync(db: Session, job: str = "sync_inventory") -> dict[str, SyncRun | None]:
    newest = db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()))
    success = db.scalar(
        select(SyncRun)
        .where(SyncRun.job == job, SyncRun.status == "success")
        .order_by(SyncRun.id.desc())
    )
    return {"newest": newest, "success": success}


@router.get("/")
def overview(request: Request, db: Session = Depends(get_db)):
    products = db.scalars(select(Product).where(Product.active).order_by(Product.name)).all()
    skus = db.scalars(select(Sku)).all()
    rows = latest_stock(db)

    skus_by_product: dict[int | None, list[Sku]] = {}
    for sku in skus:
        skus_by_product.setdefault(sku.product_id, []).append(sku)

    cards = []
    for product in products:
        product_skus = skus_by_product.get(product.id, [])
        ids = {s.id for s in product_skus}
        cards.append(
            {
                "product": product,
                "variant_count": len(build_variants(product_skus, [])),
                "stock": visible(total_by_marketplace(r for r in rows if r.sku_id in ids)),
            }
        )

    unassigned = len(build_variants(skus_by_product.get(None, []), []))
    return templates.TemplateResponse(
        request,
        "overview.html",
        {"cards": cards, "unassigned": unassigned, "sync": last_sync(db), "sku_count": len(skus)},
    )
