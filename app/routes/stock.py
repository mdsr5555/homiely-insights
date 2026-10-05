"""Stock tab: one card per SKU ticked on the Products tab, with status, stock, forecast and sales."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.routes.overview import last_sync
from app.services.forecast import STOCK_TAB_FORECAST_DAYS
from app.services.orders import production_units
from app.services.shipments import missing_fba_ids, storage_units, transit_units
from app.services.sales import (
    forecasts,
    local_today,
    primary_marketplace,
    sales_by_channel,
    sales_totals,
    sku_statuses,
)
from app.services.skus import listed_skus
from app.services.stock import StockLevels, latest_stock, shared_fnskus, stock_by_sku
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

SORTS = {"low": "Low stock first", "best": "Best selling first"}
BEST_SELLING_DAYS = 30


@router.get("/stock")
def stock_page(request: Request, q: str = "", sort: str = "low", db: Session = Depends(get_db)):
    if sort not in SORTS:
        sort = "low"
    skus = listed_skus(db, search=q, only_ticked=True)
    ids = [s.id for s in skus]
    today = local_today()
    primary = primary_marketplace()
    per_sku = stock_by_sku(latest_stock(db, ids))
    statuses = sku_statuses(db, skus, today)
    sales = sales_totals(db, ids, today)
    predicted = forecasts(db, ids, today, STOCK_TAB_FORECAST_DAYS)
    production = production_units(db, ids)
    storage = storage_units(db, ids)
    transit = transit_units(db, ids)
    no_fba_id = missing_fba_ids(db, ids)

    cards = []
    for sku in skus:
        stock = per_sku.get(sku.id, {})
        # The main marketplace is always shown (zeros matter for a SKU you watch);
        # any other enabled marketplace only when it has stock.
        shown = {m: levels for m, levels in stock.items() if m != primary and not levels.is_empty}
        status, rate = statuses[sku.id]
        cards.append(
            {
                "sku": sku,
                "stock": {primary: stock.get(primary, StockLevels()), **shown},
                "status": status,
                "forecast": predicted[sku.id],
                "production": production[sku.id],
                "storage": storage[sku.id],
                "transit": transit[sku.id],
                "no_fba_id": no_fba_id.get(sku.id, []),
                "rate": rate,
            }
        )

    if sort == "best":
        cards.sort(key=lambda c: (-sales[c["sku"].id][BEST_SELLING_DAYS], c["sku"].seller_sku))
    else:
        # Fewest days left first; SKUs with no recent sales go last.
        cards.sort(
            key=lambda c: (
                c["status"].days_left is None,
                c["status"].days_left or 0,
                c["sku"].seller_sku,
            )
        )

    return templates.TemplateResponse(
        request,
        "stock.html",
        {
            "cards": cards,
            "sales_by_channel": sales_by_channel(db, ids, today),
            "forecast_days": STOCK_TAB_FORECAST_DAYS,
            "shared": shared_fnskus(db),
            "sync": last_sync(db),
            "q": q,
            "sort": sort,
            "sorts": SORTS,
            "any_ticked": bool(skus) or bool(q and listed_skus(db, only_ticked=True)),
        },
    )
