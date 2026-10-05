"""Stock tab: one card per SKU ticked on the Products tab, with stock, forecast and sales."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.routes.overview import last_sync
from app.services.forecast import PERIODS, STOCK_TAB_FORECAST_DAYS, forecast_units
from app.services.sales import local_today, primary_marketplace, sales_rates, sales_totals
from app.services.skus import listed_skus
from app.services.stock import StockLevels, latest_stock, shared_fnskus, stock_by_sku
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])


@router.get("/stock")
def stock_page(request: Request, db: Session = Depends(get_db)):
    skus = listed_skus(db, only_ticked=True)
    ids = [s.id for s in skus]
    today = local_today()
    primary = primary_marketplace()
    per_sku = stock_by_sku(latest_stock(db, ids))
    rates = sales_rates(db, ids, today)

    cards = []
    for sku in skus:
        stock = per_sku.get(sku.id, {})
        # The main marketplace is always shown (zeros matter for a SKU you watch);
        # any other enabled marketplace only when it has stock.
        shown = {
            m: levels
            for m, levels in stock.items()
            if m != primary and not levels.is_empty
        }
        rate = rates[sku.id]
        cards.append(
            {
                "sku": sku,
                "stock": {primary: stock.get(primary, StockLevels()), **shown},
                "forecast": forecast_units(rate.per_day, STOCK_TAB_FORECAST_DAYS),
                "rate": rate,
            }
        )

    return templates.TemplateResponse(
        request,
        "stock.html",
        {
            "cards": cards,
            "sales": sales_totals(db, ids, today),
            "periods": PERIODS,
            "forecast_days": STOCK_TAB_FORECAST_DAYS,
            "shared": shared_fnskus(db),
            "sync": last_sync(db),
        },
    )
