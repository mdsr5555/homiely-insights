"""Products tab: every listed child SKU, one row each.

Super admins and admins only: they tick "Show in Stock" and archive/restore SKUs. Inventory
managers don't see the tab, and the server refuses its pages and actions (they can still
open SKU pages from Stock cards, orders and shipments).
"""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.db import get_db
from app.models import Sku, User
from app.services.skus import listed_skus
from app.services.stock import latest_stock, stock_by_sku
from app.templating import flash, templates

router = APIRouter(dependencies=[Depends(current_user)])


def _products_url(q: str = "", ticked: bool = False, archived: bool = False) -> str:
    """Back to the Products list with the same filters (built here, never taken from input)."""
    params = {"q": q.strip(), "ticked": "true" if ticked else "", "archived": "true" if archived else ""}
    query = urlencode({k: v for k, v in params.items() if v})
    return f"/products?{query}" if query else "/products"


@router.get("/products")
def products_page(
    request: Request,
    user: User = Depends(require("products.view")),
    q: str = "",
    ticked: bool = False,
    archived: bool = False,
    fbm: bool = False,
    db: Session = Depends(get_db),
):
    from app.services.accounts import can
    if not can(user, 'products.amazon'):  # Products -> Master products for everyone else
        return RedirectResponse('/catalogue', 303)
    params=dict(request.query_params);params['view']='amazon'
    return RedirectResponse('/catalogue?'+urlencode(params),303)


def amazon_listings_page(request,q,ticked,archived,fbm,unlinked,db):
    # FBA SKUs only, unless "Show FBM" is ticked.
    skus = listed_skus(db, search=q, only_ticked=ticked, archived=archived, include_fbm=fbm)
    if unlinked:skus=[s for s in skus if s.master_variant_id is None]
    stock = stock_by_sku(latest_stock(db, [s.id for s in skus]))
    return templates.TemplateResponse(
        request,
        "products.html",
        {"skus": skus, "stock": stock, "q": q, "ticked": ticked, "archived": archived, "fbm": fbm,"unlinked":unlinked},
    )


def _get_child_sku(db: Session, sku_id: int) -> Sku:
    sku = db.get(Sku, sku_id)
    if sku is None or sku.is_parent:
        raise HTTPException(status_code=404, detail="SKU not found")
    return sku


@router.post("/skus/{sku_id}/show-in-overview", status_code=204)
def set_show_in_overview(
    sku_id: int,
    show: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(require("products.archive")),
):
    """Saves the "Show in Stock" tick box straight away (htmx). Unticked sends nothing."""
    sku=_get_child_sku(db,sku_id)
    sku.show_in_overview=show
    if sku.master_product and sku.master_product.show_in_stock!=show:
        from app.services import catalogue
        before=catalogue.snapshot(sku.master_product)
        sku.master_product.show_in_stock=show;sku.master_product.version+=1
        catalogue.audit(db,'stock_visibility_changed',user,sku.master_product,before=before,after=catalogue.snapshot(sku.master_product))
    return Response(status_code=204)


@router.post("/skus/{sku_id}/archive")
def set_archived(
    sku_id: int,
    request: Request,
    archived: bool = Form(...),
    showing_archived: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(require("products.archive")),
):
    """Archive or restore one SKU. With htmx, the row disappears from the current list."""
    sku = _get_child_sku(db, sku_id)
    sku.archived = archived
    if request.headers.get("HX-Request"):
        # Archiving moves the SKU out of the list being shown, so its row just goes.
        return HTMLResponse("")
    flash(request, f"{'Archived' if archived else 'Restored'} {sku.seller_sku}.")
    return RedirectResponse(_products_url(archived=showing_archived), status_code=303)
