"""Products -> Product cost: the landed unit cost of each SKU per destination and shipment
(services/landed_cost.py), read-only: one group per SKU, a row per destination with its latest
cost, and its history underneath. GBP is shown at today's ECB rate (display only). Super admins
choose whether Profit & Loss uses landed costs (on Reports -> Product costs)."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import CompanyProfile, ProductVariant, SHIPMENT_DESTINATIONS, User
from app.services import landed_cost, missing_costs
from app.services.missing_costs import cents
from app.services.sales import local_today
from app.templating import flash, templates

router = APIRouter(prefix="/products/cost", dependencies=[Depends(require("product_cost.view"))])


def _back(form) -> str:
    back = str(form.get("back") or "")
    return back if back.startswith("/products/cost") or back.startswith("/reports/") else "/reports/product-costs"


@router.get("")
def product_cost(request: Request, q: str = "", destination: str = "", db: Session = Depends(get_db)):
    costs = landed_cost.all_costs(db)
    groups = landed_cost.grouped(costs)
    missing = missing_costs.missing(db, local_today(), costs)
    text = q.strip().lower()
    if text:
        missing = [m for m in missing if text in m.product.master_sku.lower() or text in (m.product.name or "").lower()]
    if text:
        groups = [g for g in groups if any(text in (value or "").lower()
                                           for s in g.skus for value in (s.display_sku, s.title, s.display_name))]
    if destination in SHIPMENT_DESTINATIONS:
        for g in groups:
            g.rows = [r for r in g.rows if r.destination == destination]
        groups = [g for g in groups if g.rows]
    return templates.TemplateResponse(request, "product_cost.html", {
        "groups": groups, "destinations": SHIPMENT_DESTINATIONS, "v": {"q": q, "destination": destination},
        "rate": landed_cost.today_rate(db), "card_fee": landed_cost.CARD_FEE_PERCENT,
        "fx": landed_cost.TodayFx.load(db), "cost_money": landed_cost.money,
        "missing": missing, "shown_price": missing_costs.shown_price,
    })


@router.post("/missing/{variant_id}")
def save_missing_cost(variant_id: int, request: Request, price: str = Form(""), vat_included: str = Form(""),
                      cost: str = Form(""), vat: str = Form(""),
                      db: Session = Depends(get_db), user: User = Depends(require("product_cost.manual_edit"))):
    """Missing product costs: a product's unit cost from today, always with 20% VAT: `price`
    including it (`vat_included` ticked) or excluding it; `cost` excl. VAT with an optional `vat` %
    also works.
    Saved in place (JSON) from the page; a plain form post comes back to the page."""
    product = db.get(ProductVariant, variant_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    wants_json = "application/json" in request.headers.get("accept", "")
    try:
        if price.strip() or not cost.strip():
            row = missing_costs.set_price(db, product, price, bool(vat_included), user.name or user.email, local_today())
            ticked = bool(vat_included)
        else:
            row = missing_costs.set_cost(db, product, cost, vat, user.name or user.email, local_today())
            ticked = None
    except missing_costs.ManualCostError as exc:
        db.rollback()
        if wants_json:
            return JSONResponse({"error": str(exc)}, status_code=400)
        flash(request, f"{product.master_sku}: {exc}", "error")
        return RedirectResponse("/products/cost#missing-costs", status_code=303)
    db.commit()
    from app.services import pnl
    pnl.clear_cache()
    entry = missing_costs._entry(row)
    shown, default_tick = missing_costs.shown_price(entry)
    if ticked is False:  # left as typed: excluding VAT
        shown = cents(entry.unit_cost_gbp)
    ticked = default_tick if ticked is None else ticked
    if wants_json:
        return JSONResponse({"price": f"{shown:.2f}", "vat_included": ticked,
                             "cost": f"{entry.unit_cost_gbp:.2f}", "vat": missing_costs.pct(entry.vat_percent),
                             "inc": f"{entry.unit_cost_inc:.2f}", "set_on": f"{row.effective_from:%d/%m/%Y}", "by": row.created_by or ""})
    flash(request, f"{product.master_sku}: £{shown:,.2f} {'incl.' if ticked else 'excl.'} VAT from {row.effective_from:%d/%m/%Y}.")
    return RedirectResponse("/products/cost#missing-costs", status_code=303)


@router.post("/settings")
async def save_settings(request: Request, db: Session = Depends(get_db), user: User = Depends(require("product_cost.edit"))):
    """Whether Profit & Loss uses landed costs where no manual cost is entered (Reports ->
    Product costs)."""
    form = await request.form()
    profile = db.get(CompanyProfile, 1)
    if profile is None:
        profile = CompanyProfile(id=1)
        db.add(profile)
    if "landed_costs_in_pnl" in form:
        profile.landed_costs_in_pnl = form.get("landed_costs_in_pnl") == "yes"
    db.commit()
    flash(request, "Landed costs in Profit & Loss: " + ("on." if profile.landed_costs_in_pnl else "off."))
    return RedirectResponse(_back(form), status_code=303)
