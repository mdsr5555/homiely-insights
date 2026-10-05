"""Shipments: a placeholder until shipments are built (PLAN.md). Production became Orders."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.auth import current_user
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])


@router.get("/shipments")
def shipments(request: Request):
    return templates.TemplateResponse(
        request,
        "coming_soon.html",
        {
            "title": "Shipments",
            "blurb": "Track stock on its way from suppliers to Amazon and the storage unit. It will "
            "feed the \"Transit\" figures on the Stock tab, and the shipped units on orders.",
        },
    )


@router.get("/production")
def production():
    """The old Production tab is now Orders."""
    return RedirectResponse("/orders", status_code=301)
