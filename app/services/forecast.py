"""Forecast settings and (from v0.4) forecast maths. See PLAN.md section 8."""
from sqlalchemy.orm import Session

from app.models import ForecastSettings

DAYS_PER_MONTH = 30
HISTORY_MIN_DAYS = 14
HISTORY_MAX_DAYS = 365  # sales are backfilled for one year
MAX_DAYS = 1000


def get_forecast_settings(session: Session) -> ForecastSettings:
    """The single settings row, created with defaults if it's missing."""
    settings = session.get(ForecastSettings, 1)
    if settings is None:
        settings = ForecastSettings(
            id=1, lead_time_days=60, safety_days=14, target_cover_days=90, history_days=180
        )
        session.add(settings)
        session.flush()
    return settings


def history_to_form(days: int) -> tuple[int, str]:
    """180 -> (6, 'months'); 45 -> (45, 'days')."""
    if days >= DAYS_PER_MONTH and days % DAYS_PER_MONTH == 0:
        return days // DAYS_PER_MONTH, "months"
    return days, "days"


def history_from_form(value: int, unit: str) -> int:
    """(6, 'months') -> 180. Stored as days; a month counts as 30 days."""
    if unit == "months":
        return value * DAYS_PER_MONTH
    if unit == "days":
        return value
    raise ValueError(f"unknown unit: {unit}")
