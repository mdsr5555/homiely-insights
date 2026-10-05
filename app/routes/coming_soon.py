"""Shipments and Production: placeholders until those features are built (PLAN.md)."""
from fastapi import APIRouter, Depends, Request

from app.auth import current_user
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])

PAGES = {
    "shipments": (
        "Shipments",
        "Track stock on its way from suppliers to Amazon and the storage unit. It will feed the "
        "\"Transit\" figures on the Stock tab.",
    ),
    "production": (
        "Production",
        "Track stock being made at suppliers. It will feed the \"Production\" figures on the Stock tab.",
    ),
}


@router.get("/shipments")
def shipments(request: Request):
    return _page(request, "shipments")


@router.get("/production")
def production(request: Request):
    return _page(request, "production")


def _page(request: Request, key: str):
    title, blurb = PAGES[key]
    return templates.TemplateResponse(request, "coming_soon.html", {"title": title, "blurb": blurb})
