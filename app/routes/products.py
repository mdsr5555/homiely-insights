"""Products tab: every listed child SKU, one row each, with a "Show in overview" tick."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Sku
from app.services.skus import listed_skus
from app.services.stock import latest_stock, stock_by_sku
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])


@router.get("/products")
def products_page(
    request: Request, q: str = "", ticked: bool = False, db: Session = Depends(get_db)
):
    skus = listed_skus(db, search=q, only_ticked=ticked)
    stock = stock_by_sku(latest_stock(db, [s.id for s in skus]))
    return templates.TemplateResponse(
        request,
        "products.html",
        {"skus": skus, "stock": stock, "q": q, "ticked": ticked},
    )


@router.post("/skus/{sku_id}/show-in-overview", status_code=204)
def set_show_in_overview(sku_id: int, show: bool = Form(False), db: Session = Depends(get_db)):
    """Saves the tick box straight away (htmx). An unticked box sends nothing, so False."""
    sku = db.get(Sku, sku_id)
    if sku is None or sku.is_parent:
        raise HTTPException(status_code=404, detail="SKU not found")
    sku.show_in_overview = show
    return Response(status_code=204)
