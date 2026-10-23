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
    SPLIT_RECENT_DAYS,
    forecast_groups,
    group_forecasts,
    local_today,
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
    # The master product's forecast: every marketplace's sales combined (Amazon UK, Amazon
    # France, eBay); without a master product, the SKUs sharing this barcode (same stock).
    ids, product_id = forecast_groups(db, [sku])[sku.id]
    group = group_forecasts(db, {sku.id: (ids, product_id)}, today, days)[sku.id]
    own = group.forecast
    rows = latest_stock(db, ids)
    stock = sum(amazon_stock(snapshot) for snapshot in _snapshots(db, rows))
    return {
        "days": days,
        "label": PERIODS[days],
        "forecast": own,
        "units": own.units,
        "rate": own.base,
        "season": own.seasonality,
        "history_days": HISTORY_DAYS,
        "split": group.split,
        "split_recent": group.split_recent,
        "split_recent_days": SPLIT_RECENT_DAYS,
        "master": sku.master_product if product_id else None,
        "shared_with": [] if product_id else [s for s in db.scalars(select(Sku).where(Sku.id.in_(ids))) if s.id != sku.id],
        "pool_rate": own.per_day,
        "stock": stock,
        "has_snapshot": bool(rows),
        "coverage": stock_coverage(stock, own.per_day, days, today),
    }


def _snapshots(db: Session, rows) -> list:
    """The latest snapshot of each Amazon stock pool (every marketplace, each pool once)."""
    from app.models import InventorySnapshot
    from app.services.stock import dedupe_pools

    return [db.scalar(select(InventorySnapshot).where(InventorySnapshot.sku_id == r.sku_id, InventorySnapshot.marketplace == r.marketplace,
                                                       InventorySnapshot.captured_at == r.captured_at).limit(1)) for r in dedupe_pools(rows)]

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
