"""The Returns tab (admins and read-only users), with two tabs: Amazon returns (UK and FR, each
return under its own order's marketplace: return rates, the most returned SKUs, reasons,
conditions and the list itself; services/returns.py) and eBay returns (coming soon)."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import require
from app.config import get_settings
from app.db import get_db
from app.services import returns
from app.services.sales import local_today
from app.templating import templates

router = APIRouter(dependencies=[Depends(require("returns.view"))])


@router.get("/returns")
def returns_page(
    request: Request,
    market: str = "",
    days: int = 30,
    sku: str = "",
    reason: str = "",
    tab: str = "amazon",
    db: Session = Depends(get_db),
):
    if tab == "ebay":
        return templates.TemplateResponse(request, "returns_ebay.html", {"tab": "ebay"})
    settings = get_settings()
    marketplaces = settings.returns_marketplace_list
    days = days if days in returns.PERIODS else 30
    market = market.upper() if market.upper() in marketplaces else ""
    data = returns.page_data(db, local_today(), marketplaces, market, days, sku, reason)
    return templates.TemplateResponse(
        request,
        "returns.html",
        {
            **data,
            "marketplaces": marketplaces,
            # Marketplaces whose sales aren't synced have no return rate.
            "sales_synced": set(settings.marketplaces),
            "market": market,
            "days": days,
            "sku": sku,
            "reason": reason,
            "periods": returns.PERIODS,
            "reason_label": returns.reason_label,
            "disposition_label": returns.disposition_label,
            "synced_at": returns.synced_at(db),
            "tab": "amazon",
        },
    )
