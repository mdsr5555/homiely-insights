"""Old addresses that moved: the Production tab became Orders."""
from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse

from app.auth import require

router = APIRouter(dependencies=[Depends(require("stock.view"))])


@router.get("/production")
def production():
    """The old Production tab is now Orders."""
    return RedirectResponse("/orders", status_code=301)
