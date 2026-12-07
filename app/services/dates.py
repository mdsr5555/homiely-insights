"""Dates in the UK format: DD/MM/YYYY on every page, in every form and in every message.

Forms post DD/MM/YYYY; the parser also takes YYYY-MM-DD (what older pages and scripts sent).
"""
import re
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.config import get_settings

UK_DATE = re.compile(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\s*$")
ISO_DATE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\s*$")
HINT = "DD/MM/YYYY"
# The one delivery-time default: a new shipment's or DDP order's ETA is dispatch (or today) + this,
# and an agreement with no delivery date says "within 45 days of dispatch" (or of the goods
# being ready). A date entered on the order or shipment always wins.
DEFAULT_DELIVERY_DAYS = 45


def within_default(of: str = "dispatch") -> str:
    """'within 45 days of dispatch': what an agreement says when no delivery date is entered."""
    return f"within {DEFAULT_DELIVERY_DAYS} days of {of}"


class DateError(ValueError):
    """A date that isn't DD/MM/YYYY (or isn't a real day); the message names the field."""


def parse(value: str | None, label: str, required: bool = False) -> date | None:
    """`value` as a date. Blank gives None (or, if `required`, an error naming `label`)."""
    text = (value or "").strip()
    if not text:
        if required:
            raise DateError(f"Please enter the {label} ({HINT}).")
        return None
    if m := UK_DATE.match(text):
        day, month, year = (int(x) for x in m.groups())
    elif m := ISO_DATE.match(text):
        year, month, day = (int(x) for x in m.groups())
    else:
        raise DateError(f"The {label} must be a date like 25/12/2026 ({HINT}).")
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise DateError(f"The {label} isn't a real date ({text}).") from exc


def fmt(value: date | datetime | None, empty: str = "") -> str:
    """25/12/2026 (a datetime is shown as its local date)."""
    if value is None:
        return empty
    if isinstance(value, datetime):
        value = local_date(value)
    return f"{value:%d/%m/%Y}"


def local_date(value: datetime) -> date:
    """The day `value` falls on in our timezone (stored times are UTC)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(ZoneInfo(get_settings().timezone)).date()
