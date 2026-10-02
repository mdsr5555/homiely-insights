"""SKU page: identifiers, current stock and recent snapshots for one seller SKU."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import get_settings
from app.db import get_db
from app.models import InventorySnapshot, Sku
from app.services.stock import StockLevels, latest_stock, variant_key, visible
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

HISTORY_ROWS = 30


@router.get("/skus/{sku_id}")
def sku_page(sku_id: int, request: Request, db: Session = Depends(get_db)):
    sku = db.get(Sku, sku_id)
    if sku is None or sku.is_parent:
        raise HTTPException(status_code=404, detail="SKU not found")

    # Other SKUs on the same ASIN (same variant), and those sharing this barcode.
    others = db.scalars(select(Sku).where(Sku.id != sku.id, Sku.is_parent.is_(False))).all()
    key = variant_key(sku.asin, sku.seller_sku)
    variant_skus = [s for s in others if variant_key(s.asin, s.seller_sku) == key]
    shares_stock = [s for s in others if sku.fnsku and s.fnsku == sku.fnsku]

    history = db.scalars(
        select(InventorySnapshot)
        .where(
            InventorySnapshot.sku_id == sku.id,
            InventorySnapshot.marketplace.in_(get_settings().marketplaces),
        )
        .order_by(InventorySnapshot.captured_at.desc(), InventorySnapshot.marketplace)
        .limit(HISTORY_ROWS)
    ).all()

    return templates.TemplateResponse(
        request,
        "sku.html",
        {
            "sku": sku,
            "stock": visible({r.marketplace: r.levels for r in latest_stock(db, [sku.id])}),
            "variant_skus": variant_skus,
            "shares_stock": shares_stock,
            "history": [(snap, StockLevels.from_snapshot(snap)) for snap in history],
        },
    )
