"""Jinja2 setup shared by all routes."""
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.services.accounts import can
from app.services.logo import logo_url


def flash(request: Request, message: str, kind: str = "ok", link: str | None = None) -> None:
    """Show a one-off message on the next page (kind: ok or error).

    `link` is shown in a copy box: used when email isn't set up, so the person who
    created an invite or reset can pass the link on themselves.
    """
    request.session["flash"] = {"message": message, "kind": kind, "link": link}


def _context(request: Request) -> dict[str, Any]:
    return {
        "flash": request.session.pop("flash", None),
        "logo_url": logo_url(),
        # Set by auth.current_user on pages that need a login.
        "me": getattr(request.state, "user", None),
        "unread": getattr(request.state, "unread", 0),
        "can": can,
    }


def _num(value: int | None) -> str:
    return "–" if value is None else f"{value:,}"


def _local(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(ZoneInfo(get_settings().timezone))


def _localtime(value: datetime | None) -> str:
    """2 Oct 2026, 14:05"""
    if value is None:
        return "never"
    local = _local(value)
    return f"{local.day} {local:%b %Y, %H:%M}"


def _shorttime(value: datetime | None) -> str:
    """2 Oct 14:05 (fits narrow phone tables)."""
    if value is None:
        return "never"
    local = _local(value)
    return f"{local.day} {local:%b %H:%M}"


templates = Jinja2Templates(
    directory=Path(__file__).parent / "templates", context_processors=[_context]
)
templates.env.filters["num"] = _num
templates.env.filters["localtime"] = _localtime
templates.env.filters["shorttime"] = _shorttime
