"""SKU page: identifiers, current stock, recent snapshots and a forecast for one seller SKU."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import get_settings
from app.db import get_db
from app.models import InventorySnapshot, Sku
from app.services.forecast import (
    HISTORY_DAYS,
    PERIODS,
    amazon_stock,
    forecast_units,
    stock_coverage,
)
from app.services.sales import latest_snapshot, local_today, pool_skus, sales_rates, sales_totals
from app.services.stock import StockLevels, latest_stock, visible
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

HISTORY_ROWS = 30
DEFAULT_FORECAST_DAYS = 30


def _get_sku(db: Session, sku_id: int) -> Sku:
    sku = db.get(Sku, sku_id)
    if sku is None or sku.is_parent:
        raise HTTPException(status_code=404, detail="SKU not found")
    return sku


def forecast_context(db: Session, sku: Sku, days: int, today: date) -> dict:
    """Everything the forecast section shows for `days` days ahead."""
    if days not in PERIODS:
        raise HTTPException(status_code=400, detail="Unknown forecast period")
    # SKUs sharing this barcode sell from the same stock, so stock cover uses their
    # combined rate; the expected units are for this SKU alone.
    pool = pool_skus(db, sku)
    rates = sales_rates(db, [s.id for s in pool], today)
    own = rates[sku.id]
    pool_rate = sum(r.per_day for r in rates.values())
    snapshot = latest_snapshot(db, sku.id)
    stock = amazon_stock(snapshot) if snapshot else 0
    return {
        "days": days,
        "label": PERIODS[days],
        "units": forecast_units(own.per_day, days),
        "rate": own,
        "history_days": HISTORY_DAYS,
        "shared_with": [s for s in pool if s.id != sku.id],
        "pool_rate": pool_rate,
        "stock": stock,
        "has_snapshot": snapshot is not None,
        "coverage": stock_coverage(stock, pool_rate, days, today),
    }


@router.get("/skus/{sku_id}")
def sku_page(
    sku_id: int, request: Request, days: int | None = None, db: Session = Depends(get_db)
):
    sku = _get_sku(db, sku_id)

    # Other SKUs on the same ASIN, and those sharing this barcode.
    others = db.scalars(select(Sku).where(Sku.id != sku.id, Sku.is_parent.is_(False))).all()
    same_asin = [s for s in others if sku.asin and s.asin == sku.asin]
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
            "same_asin": same_asin,
            "shares_stock": shares_stock,
            "history": [(snap, StockLevels.from_snapshot(snap)) for snap in history],
            "multi_market": len({snap.marketplace for snap in history}) > 1,
            "periods": PERIODS,
            "sales": sales_totals(db, [sku.id], local_today())[sku.id],
            "selected_days": days or DEFAULT_FORECAST_DAYS,
            # Without JavaScript the form reloads the page with ?days=...
            "forecast": forecast_context(db, sku, days, local_today()) if days else None,
        },
    )


@router.get("/skus/{sku_id}/forecast")
def sku_forecast(sku_id: int, request: Request, days: int, db: Session = Depends(get_db)):
    """Just the forecast result, swapped into the SKU page by htmx."""
    sku = _get_sku(db, sku_id)
    return templates.TemplateResponse(
        request, "_forecast.html", {"f": forecast_context(db, sku, days, local_today())}
    )
