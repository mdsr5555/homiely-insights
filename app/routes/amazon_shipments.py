"""Shipments → Amazon shipments: every FBA inbound shipment Amazon has for us (UK and FR),
read-only (services/amazon_fba_shipments.py). Only search, filters and sorting: nothing here
changes anything. Its own router, included before the Shipments one so /shipments/amazon isn't
taken for a shipment number."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import require
from app.config import get_settings
from app.db import get_db
from app.services import amazon_fba_shipments as fba
from app.services import amazon_inbound
from app.services.sales import local_today
from app.templating import templates

router = APIRouter(prefix="/shipments/amazon", dependencies=[Depends(require("shipments.view"))])


@router.get("")
def amazon_shipments_page(request: Request, period: str = fba.DEFAULT_PERIOD, status: str = "", marketplace: str = "",
                          issue: str = "", route: str = "", q: str = "", sort: str = fba.DEFAULT_SORT, db: Session = Depends(get_db)):
    period = period if period in fba.PERIODS else fba.DEFAULT_PERIOD
    sort = sort if sort in fba.SORTS else fba.DEFAULT_SORT
    issue = issue if issue in fba.ISSUES else ""
    marketplace = marketplace if marketplace in ("UK", "FR") else ""
    route = route if route in fba.ROUTES else ""
    statuses = fba.statuses(db)
    status = status if status in statuses else ""
    found = fba.rows(db, local_today(), period=period, status=status, marketplace=marketplace, issue=issue, q=q, sort=sort, route=route)
    return templates.TemplateResponse(request, "shipments_amazon.html", {
        "tab": "amazon", "rows": found, "periods": fba.PERIODS, "period": period, "statuses": statuses, "status": status,
        "marketplace": marketplace, "issues": fba.ISSUES, "issue": issue, "routes": fba.ROUTES, "route": route,
        "seller_central": amazon_inbound.seller_central_url, "shipped_late_days": fba.SHIPPED_LATE_DAYS, "q": q, "sorts": fba.SORTS, "sort": sort,
        "last_synced": fba.last_synced(db), "sync_times": fba.SYNC_TIMES, "manual_sync": not get_settings().syncs_scheduled,
        "units": (sum(r.shipment.units_shipped or 0 for r in found), sum(r.shipment.units_received or 0 for r in found)),
        "with_issues": sum(1 for r in found if r.issues),
    })
