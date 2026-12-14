"""Jinja2 setup shared by all routes."""
import hashlib
import secrets
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.services.dates import DEFAULT_DELIVERY_DAYS
from app.config import get_settings
from app.models import CHANNEL_LABELS, CURRENCY_SYMBOLS, UNITS_SOLD_ROWS
from app.services.accounts import amazon_report_tabs, can, reports_start
from app.services.forecast import PERIODS
from app.services.logo import logo_url
from app.services.orders import plain_number
from app.services.tags import chip_class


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
        "amazon_report_tabs": amazon_report_tabs,
        "reports_start": reports_start,
        # Stock status thresholds, for the explanations on Stock / SKU pages.
        "lead_time_days": get_settings().lead_time_days,
        "target_cover_days": get_settings().target_cover_days,
        "order_now_days": get_settings().order_now_days,
        "order_soon_days": get_settings().order_soon_days,
        # STORAGE_AUTOMATION: whether receipts change Storage (off until Storage is redesigned).
        "storage_automation": get_settings().storage_automation,
    }


def _num(value: int | None) -> str:
    return "–" if value is None else f"{value:,}"


def _local(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(ZoneInfo(get_settings().timezone))


# Dates are UK style everywhere: DD/MM/YYYY (services/dates.py).


def _localtime(value: datetime | None) -> str:
    """02/10/2026 14:05"""
    if value is None:
        return "never"
    return f"{_local(value):%d/%m/%Y %H:%M}"


def _daytime(value: datetime | None) -> str:
    """17/11 14:15 (the day and time, for short status lines)."""
    if value is None:
        return "never"
    return f"{_local(value):%d/%m %H:%M}"


def _shorttime(value: datetime | None) -> str:
    """02/10/2026 14:05 (the same as localtime; kept for the narrow tables that use it)."""
    return _localtime(value)


def _shortdate(value: date | datetime | None) -> str:
    """28/10/2026"""
    if value is None:
        return "–"
    if isinstance(value, datetime):
        value = _local(value).date()
    return f"{value:%d/%m/%Y}"


def _form_token() -> str:
    """A one-time token for a form (hidden input "form_token"): a second submission with the
    same token is recognised as a repeat (services/idempotency.py)."""
    return secrets.token_urlsafe(18)


templates = Jinja2Templates(
    directory=Path(__file__).parent / "templates", context_processors=[_context]
)
templates.env.filters["num"] = _num


def _fromjson(text):
    """A JSON object stored as text (e.g. an eBay ad read's month), {} if it isn't one."""
    import json
    try:
        value = json.loads(text or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


templates.env.filters["fromjson"] = _fromjson
templates.env.filters["localtime"] = _localtime
templates.env.filters["shorttime"] = _shorttime
templates.env.filters["daytime"] = _daytime
templates.env.filters["shortdate"] = _shortdate
templates.env.filters["ukdate"] = _shortdate
templates.env.globals["form_token"] = _form_token
templates.env.globals["DATE_HINT"] = "DD/MM/YYYY"
templates.env.globals["DEFAULT_DELIVERY_DAYS"] = DEFAULT_DELIVERY_DAYS
# Available in every template and macro.
templates.env.globals["CHANNEL_LABELS"] = CHANNEL_LABELS
templates.env.globals["UNITS_SOLD_ROWS"] = UNITS_SOLD_ROWS
templates.env.globals["PERIOD_LABELS"] = PERIODS
templates.env.globals["PERIOD_SHORT"] = {7: "7d", 30: "30d", 90: "3m", 180: "6m", 365: "1y"}
templates.env.globals["CURRENCY_SYMBOLS"] = CURRENCY_SYMBOLS


def _charge_text(*args):
    from app.services.order_charges import text
    return text(*args)


templates.env.globals["charge_text"] = _charge_text  # an order's VAT / miscellaneous charge, as it reads
templates.env.filters["plain"] = plain_number


def _kg(value) -> str:
    """A weight in kg: always 2 decimals (9.99)."""
    from decimal import ROUND_HALF_UP, Decimal
    return "" if value is None or value == "" else f"{Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


templates.env.filters["kg"] = _kg
templates.env.filters["dp2"] = _kg  # any amount to 2 decimals (money: Products -> Product cost)


def _filesize(value: int | None) -> str:
    """1536 -> "1.5 KB" (for backup sizes)."""
    size = float(value or 0)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} bytes" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _environment() -> dict[str, Any]:
    """Which copy this is, for the banner on every page outside production."""
    s = get_settings()
    return {
        "name": s.app_env, "label": s.app_env.upper(), "is_prod": s.is_prod,
        "mail_to": s.mail_redirect_to.strip(), "syncs": s.syncs_scheduled, "asana": s.asana_configured,
    }


templates.env.filters["filesize"] = _filesize
templates.env.globals["environment"] = _environment
# Tag chips in their colour, anywhere: {{ tag_chip(t.colour) }}
templates.env.globals["tag_chip"] = chip_class


def _ready_text(order) -> str:
    """"01/12/2026", or "≈ 01/12/2026 (estimated, deposit not yet paid)", or ""."""
    if order is None or order.expected_ready_date is None:
        return ""
    text = _shortdate(order.expected_ready_date)
    return f"≈ {text} (estimated, deposit not yet paid)" if order.ready_is_estimate else text


templates.env.globals["ready_text"] = _ready_text


STATIC = Path(__file__).parent / "static"


@lru_cache(maxsize=None)
def static_url(path: str) -> str:
    """/static/freight.js?v=1a2b3c4d: the file's own content hash, so a browser never keeps
    an old copy of a script or stylesheet after a deploy (Starlette sends no Cache-Control,
    so browsers otherwise cache static files by guesswork, possibly for hours)."""
    digest = hashlib.sha256((STATIC / path).read_bytes()).hexdigest()[:10]
    return f"/static/{path}?v={digest}"


templates.env.globals["static_url"] = static_url
