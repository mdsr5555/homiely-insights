"""Jinja2 setup shared by all routes."""
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.models import CHANNEL_LABELS, CURRENCY_SYMBOLS
from app.services.accounts import can
from app.services.forecast import PERIODS
from app.services.logo import logo_url
from app.services.orders import plain_number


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
        # Stock status thresholds, for the explanations on Stock / SKU pages.
        "lead_time_days": get_settings().lead_time_days,
        "target_cover_days": get_settings().target_cover_days,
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


def _shortdate(value: date | None) -> str:
    """28 Oct (or 28 Oct 2027 when it isn't this year)."""
    if value is None:
        return "–"
    this_year = datetime.now(ZoneInfo(get_settings().timezone)).year
    return f"{value.day} {value:%b}" + (f" {value.year}" if value.year != this_year else "")


templates = Jinja2Templates(
    directory=Path(__file__).parent / "templates", context_processors=[_context]
)
templates.env.filters["num"] = _num
templates.env.filters["localtime"] = _localtime
templates.env.filters["shorttime"] = _shorttime
templates.env.filters["shortdate"] = _shortdate
# Available in every template and macro.
templates.env.globals["CHANNEL_LABELS"] = CHANNEL_LABELS
templates.env.globals["PERIOD_LABELS"] = PERIODS
templates.env.globals["PERIOD_SHORT"] = {7: "7d", 30: "30d", 90: "3m", 180: "6m", 365: "1y"}
templates.env.globals["CURRENCY_SYMBOLS"] = CURRENCY_SYMBOLS
templates.env.filters["plain"] = plain_number
