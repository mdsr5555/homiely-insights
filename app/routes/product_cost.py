"""Products -> Product cost: the landed unit cost of each SKU per destination and shipment
(services/landed_cost.py), read-only. Super admins change its settings (card fee %, each
shipment's USD -> GBP rate, using landed costs in Profit & Loss); admins and inventory managers
only view it."""
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import CompanyProfile, SHIPMENT_DESTINATIONS, Shipment, User
from app.services import landed_cost
from app.templating import flash, templates

router = APIRouter(prefix="/products/cost", dependencies=[Depends(require("product_cost.view"))])
SORTS = {"sku": lambda c: (c.sku.display_sku, c.leg.destination),
         "destination": lambda c: (c.leg.destination_label, c.sku.display_sku),
         "cost": lambda c: (c.total is None, c.total or 0),
         "date": lambda c: (c.shipment.created_at, c.shipment.id)}


def _back(request: Request, form) -> str:
    back = str(form.get("back") or "")
    return back if back.startswith("/products/cost") or back.startswith("/reports/") else "/products/cost"


@router.get("")
def product_cost(request: Request, q: str = "", destination: str = "", sku: str = "", history: bool = False,
                 sort: str = "date", order: str = "desc", db: Session = Depends(get_db)):
    rows = landed_cost.all_costs(db)
    skus = sorted({(c.sku.id, c.sku.display_sku) for c in rows}, key=lambda s: s[1])
    shown = rows if history else landed_cost.latest(rows)
    text = q.strip().lower()
    if text:
        shown = [c for c in shown if text in c.sku.display_sku.lower() or text in (c.sku.title or "").lower()
                 or text in (c.sku.display_name or "").lower()]
    if destination in SHIPMENT_DESTINATIONS:
        shown = [c for c in shown if c.leg.destination == destination]
    if sku.isdigit():
        shown = [c for c in shown if c.sku.id == int(sku)]
    sort = sort if sort in SORTS else "date"
    shown = sorted(shown, key=SORTS[sort], reverse=order != "asc")
    profile = db.get(CompanyProfile, 1)
    values = {"q": q, "destination": destination, "sku": sku, "history": "1" if history else ""}

    def sort_url(column: str) -> str:
        flip = "asc" if sort == column and order == "desc" else "desc"
        return "/products/cost?" + urlencode({**{k: v for k, v in values.items() if v}, "sort": column, "order": flip})

    return templates.TemplateResponse(request, "product_cost.html", {
        "rows": shown, "skus": skus, "destinations": SHIPMENT_DESTINATIONS, "v": values, "sort": sort, "order": order,
        "sort_url": sort_url, "card_fee": landed_cost.card_fee(db),
        "landed_in_pnl": bool(profile and profile.landed_costs_in_pnl),
        "back": str(request.url.path) + ("?" + request.url.query if request.url.query else ""),
    })


@router.post("/settings")
async def save_settings(request: Request, db: Session = Depends(get_db), user: User = Depends(require("product_cost.edit"))):
    """The card fee % and whether Profit & Loss uses landed costs (where no manual cost is entered)."""
    form = await request.form()
    profile = db.get(CompanyProfile, 1)
    if profile is None:
        profile = CompanyProfile(id=1)
        db.add(profile)
    if "card_fee_percent" in form:
        try:
            fee = Decimal(str(form["card_fee_percent"]).strip().replace("%", "")).quantize(Decimal("0.01"))
        except InvalidOperation:
            fee = None
        if fee is None or fee < 0 or fee > 20:
            flash(request, "Card fee: enter a percentage between 0 and 20.", "error")
            return RedirectResponse(_back(request, form), status_code=303)
        profile.card_fee_percent = fee
    if "landed_costs_in_pnl" in form:
        profile.landed_costs_in_pnl = form.get("landed_costs_in_pnl") == "yes"
    db.commit()
    flash(request, "Product cost settings saved.")
    return RedirectResponse(_back(request, form), status_code=303)


@router.post("/rate/{shipment_id}")
async def save_rate(shipment_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("product_cost.edit"))):
    """A shipment's USD -> GBP rate (blank removes it)."""
    form = await request.form()
    shipment = db.get(Shipment, shipment_id)
    if shipment is None:
        raise HTTPException(status_code=404)
    text = str(form.get("usd_to_gbp") or "").strip()
    if not text:
        shipment.usd_to_gbp = None
    else:
        try:
            rate = Decimal(text).quantize(Decimal("0.000001"))
        except InvalidOperation:
            rate = None
        if rate is None or rate <= 0 or rate > 10:
            flash(request, "Exchange rate: enter how many GBP one USD buys, e.g. 0.79.", "error")
            return RedirectResponse(_back(request, form), status_code=303)
        shipment.usd_to_gbp = rate
    db.commit()
    flash(request, f"{shipment.shipment_number}: exchange rate saved.")
    return RedirectResponse(_back(request, form), status_code=303)
