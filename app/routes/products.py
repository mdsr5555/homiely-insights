"""Products tab: every listed child SKU, one row each.

Admins tick "Show in Stock" and archive/unarchive (one at a time or in bulk). Inventory
managers see the list read-only; the server refuses their changes too.
"""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import update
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
    q: str = "",
    ticked: bool = False,
    archived: bool = False,
    db: Session = Depends(get_db),
):
    skus = listed_skus(db, search=q, only_ticked=ticked, archived=archived)
    stock = stock_by_sku(latest_stock(db, [s.id for s in skus]))
    return templates.TemplateResponse(
        request,
        "products.html",
        {"skus": skus, "stock": stock, "q": q, "ticked": ticked, "archived": archived},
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
    user: User = Depends(require("edit_skus")),
):
    """Saves the "Show in Stock" tick box straight away (htmx). Unticked sends nothing."""
    _get_child_sku(db, sku_id).show_in_overview = show
    return Response(status_code=204)


@router.post("/skus/{sku_id}/archive")
def set_archived(
    sku_id: int,
    request: Request,
    archived: bool = Form(...),
    showing_archived: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_skus")),
):
    """Archive or unarchive one SKU. With htmx, the row disappears from the current list."""
    sku = _get_child_sku(db, sku_id)
    sku.archived = archived
    if request.headers.get("HX-Request"):
        # Archiving moves the SKU out of the list being shown, so its row just goes.
        return HTMLResponse("")
    flash(request, f"{'Archived' if archived else 'Unarchived'} {sku.seller_sku}.")
    return RedirectResponse(_products_url(archived=showing_archived), status_code=303)


@router.post("/skus/bulk-archive")
def bulk_archive(
    request: Request,
    action: str = Form(...),
    sku_ids: list[int] = Form([]),
    q: str = Form(""),
    ticked: bool = Form(False),
    showing_archived: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(require("edit_skus")),
):
    if action not in ("archive", "unarchive"):
        raise HTTPException(status_code=400, detail="Unknown action")
    if not sku_ids:
        flash(request, "Tick at least one SKU first.", "error")
    else:
        result = db.execute(
            update(Sku)
            .where(Sku.id.in_(sku_ids), Sku.is_parent.is_(False))
            .values(archived=action == "archive")
        )
        count = result.rowcount
        flash(request, f"{action.capitalize()}d {count} SKU{'s' if count != 1 else ''}.")
    return RedirectResponse(_products_url(q, ticked, showing_archived), status_code=303)
