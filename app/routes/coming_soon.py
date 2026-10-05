"""Old addresses that moved: the Production tab became Orders."""
from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse

from app.auth import current_user

router = APIRouter(dependencies=[Depends(current_user)])


@router.get("/production")
def production():
    """The old Production tab is now Orders."""
    return RedirectResponse("/orders", status_code=301)
