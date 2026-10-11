"""SKU page: identifiers, status, current stock, sales and a forecast for one seller SKU."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require
from app.config import get_settings
from app.db import get_db
from app.models import Sku
from app.services.forecast import (
    HISTORY_DAYS,
    PERIODS,
    amazon_stock,
    stock_coverage,
)
from app.services import returns
from app.services.orders import orders_for_sku
from app.services.shipments import arrival_note, shipments_for_sku
from app.services.sales import (
    forecasts,
    latest_snapshot,
    local_today,
    pool_skus,
    sales_by_channel,
    sku_statuses,
)
from app.services.stock import latest_stock, visible
from app.templating import templates

router = APIRouter(dependencies=[Depends(require("stock.view"))])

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
    # combined (seasonally adjusted) rate; the expected units are for this SKU alone.
    pool = pool_skus(db, sku)
    predicted = forecasts(db, [s.id for s in pool], today, days)
    own = predicted[sku.id]
    pool_rate = sum(f.per_day for f in predicted.values())
    snapshot = latest_snapshot(db, sku.id)
    stock = amazon_stock(snapshot) if snapshot else 0
    return {
        "days": days,
        "label": PERIODS[days],
        "forecast": own,
        "units": own.units,
        "rate": own.base,
        "season": own.seasonality,
        "history_days": HISTORY_DAYS,
        "shared_with": [s for s in pool if s.id != sku.id],
        "pool_rate": pool_rate,
        "stock": stock,
        "has_snapshot": snapshot is not None,
        "coverage": stock_coverage(stock, pool_rate, days, today),
    }

def _with_ebay(db, sku, by_channel):
    """eBay units for the SKU's master product (eBay sales are recorded per product, not per
    Amazon SKU); "—" when it isn't linked to a master product or to eBay."""
    from datetime import UTC, datetime

    from app.services import ebay

    if sku.master_variant_id is None:
        return {**by_channel, "ebay": dict.fromkeys(by_channel["ebay"], None)}
    figures, _ = ebay.sales(db, [sku.master_variant_id], datetime.now(UTC).date(), list(by_channel["ebay"]))
    return {**by_channel, "ebay": figures[sku.master_variant_id]}


@router.get("/skus/{sku_id}")
def sku_page(
    sku_id: int, request: Request, days: int | None = None, db: Session = Depends(get_db)
):
    sku = _get_sku(db, sku_id)

    # Other SKUs on the same ASIN, and those sharing this barcode.
    others = db.scalars(select(Sku).where(Sku.id != sku.id, Sku.is_parent.is_(False))).all()
    same_asin = [s for s in others if sku.asin and s.asin == sku.asin]
    shares_stock = [s for s in others if sku.fnsku and s.fnsku == sku.fnsku]
    status, _ = sku_statuses(db, [sku], local_today())[sku.id]

    return templates.TemplateResponse(
        request,
        "sku.html",
        {
            "sku": sku,
            "status": status,
            "stock": visible({r.marketplace: r.levels for r in latest_stock(db, [sku.id])}),
            "same_asin": same_asin,
            "shares_stock": shares_stock,
            "open_orders": orders_for_sku(db, sku.id),
            "on_the_way": [(s, units, *arrival_note(s.eta, local_today())) for s, units in shipments_for_sku(db, sku.id)],
            "periods": PERIODS,
            "sales_by_channel": _with_ebay(db, sku, sales_by_channel(db, [sku.id], local_today())[sku.id]),
            # Returns: the last 90 days' return rate and the latest returns.
            "returns": returns.for_sku(db, sku, local_today(), get_settings().returns_marketplace_list),
            "reason_label": returns.reason_label,
            "disposition_label": returns.disposition_label,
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
