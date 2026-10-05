"""Jinja2 setup shared by all routes."""
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.services.logo import logo_url


def flash(request: Request, message: str, kind: str = "ok") -> None:
    """Show a one-off message on the next page (kind: ok or error)."""
    request.session["flash"] = {"message": message, "kind": kind}


def _context(request: Request) -> dict[str, Any]:
    return {"flash": request.session.pop("flash", None), "logo_url": logo_url()}


def _num(value: int | None) -> str:
    return "–" if value is None else f"{value:,}"


def _localtime(value: datetime | None) -> str:
    if value is None:
        return "never"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    local = value.astimezone(ZoneInfo(get_settings().timezone))
    return f"{local.day} {local:%b %Y, %H:%M}"


templates = Jinja2Templates(
    directory=Path(__file__).parent / "templates", context_processors=[_context]
)
templates.env.filters["num"] = _num
templates.env.filters["localtime"] = _localtime
