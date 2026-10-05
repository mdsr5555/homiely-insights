"""Overview: the SKUs ticked "Show in overview" on the Products tab, one card each."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import SyncRun
from app.services.skus import listed_skus
from app.services.stock import (
    latest_stock,
    shared_fnskus,
    stock_by_sku,
    total_by_marketplace,
    visible,
)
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
    skus = listed_skus(db, only_ticked=True)
    rows = latest_stock(db, [s.id for s in skus])
    per_sku = stock_by_sku(rows)
    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "skus": skus,
            "stock": {s.id: visible(per_sku.get(s.id, {})) for s in skus},
            # Shared barcodes are counted once in the total.
            "total": visible(total_by_marketplace(rows)),
            "shared": shared_fnskus(db),
            "sync": last_sync(db),
        },
    )
