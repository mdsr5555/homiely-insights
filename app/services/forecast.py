"""Forecast maths (PLAN.md section 8). Pure functions; database queries are in sales.py."""
import math
from collections import defaultdict
from collections.abc import Mapping, Set
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

# Defaults the forecast uses. Kept in code for now (no Settings section).
LEAD_TIME_DAYS = 60
SAFETY_DAYS = 14
TARGET_COVER_DAYS = 90
HISTORY_DAYS = 180

HALF_LIFE_WEEKS = 4  # a week 4 weeks ago counts half as much as last week
LOW_CONFIDENCE_DAYS = 30
STOCK_TAB_FORECAST_DAYS = 60
# Periods offered for sales totals and forecasts: days -> label.
PERIODS = {7: "7 days", 30: "30 days", 90: "3 months", 180: "6 months", 365: "1 year"}


@dataclass(frozen=True)
class SalesRate:
    per_day: float
    days_used: int  # days in the window the rate is based on (out-of-stock days left out)
    low_confidence: bool  # fewer than 30 days of history


NO_HISTORY = SalesRate(per_day=0.0, days_used=0, low_confidence=True)


def sales_rate(
    daily_units: Mapping[date, int],
    today: date,
    history_start: date | None,
    out_of_stock: Set[date] = frozenset(),
    history_days: int = HISTORY_DAYS,
) -> SalesRate:
    """Units per day over the last `history_days` complete days, recent weeks weighted more.

    - `history_start`: the first day we have sales history for this SKU; earlier days
      aren't counted as zero sales. None = no history.
    - Days in `out_of_stock` are left out, so stockouts don't make demand look lower.
    - The window is split into weeks (week 0 = the 7 days up to yesterday). Each week's
      rate is weighted 0.5 ** (week / 4).
    """
    end = today - timedelta(days=1)  # today isn't over yet
    if history_start is None:
        return NO_HISTORY
    first = max(today - timedelta(days=history_days), history_start)
    if first > end:
        return NO_HISTORY

    weeks: dict[int, list[int]] = defaultdict(lambda: [0, 0])  # week -> [units, days]
    day = end
    while day >= first:
        if day not in out_of_stock:
            week = weeks[(end - day).days // 7]
            week[0] += daily_units.get(day, 0)
            week[1] += 1
        day -= timedelta(days=1)

    weighted = total_weight = 0.0
    days_used = 0
    for week, (units, days) in weeks.items():
        weight = 0.5 ** (week / HALF_LIFE_WEEKS)
        weighted += weight * units / days
        total_weight += weight
        days_used += days
    per_day = weighted / total_weight if total_weight else 0.0
    return SalesRate(per_day, days_used, days_used < LOW_CONFIDENCE_DAYS)


def forecast_units(per_day: float, days: int) -> int:
    """Units expected to sell in the next `days` days, rounded to a whole number."""
    return math.floor(per_day * days + 0.5)


def amazon_stock(snapshot: Any) -> int:
    """Stock at or heading to Amazon. Pending customer orders are already sold."""
    return (
        snapshot.fulfillable
        + snapshot.fc_processing
        + snapshot.fc_transshipment
        + snapshot.inbound_working
        + snapshot.inbound_shipped
        + snapshot.inbound_receiving
    )


@dataclass(frozen=True)
class Coverage:
    covers: bool
    days_of_stock: float | None  # None when nothing is selling
    run_out: date | None  # only when the stock won't last the period


def stock_coverage(stock: int, per_day: float, days: int, today: date) -> Coverage:
    """Does `stock` last `days` days at `per_day`? If not, when does it run out?"""
    if per_day <= 0:
        return Coverage(covers=True, days_of_stock=None, run_out=None)
    days_of_stock = max(stock, 0) / per_day
    if days_of_stock >= days:
        return Coverage(covers=True, days_of_stock=days_of_stock, run_out=None)
    return Coverage(
        covers=False,
        days_of_stock=days_of_stock,
        run_out=today + timedelta(days=math.floor(days_of_stock)),
    )
