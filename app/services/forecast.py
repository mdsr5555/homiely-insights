"""Forecast maths (PLAN.md section 8). Pure functions; database queries are in sales.py."""
import math
from collections import defaultdict
from collections.abc import Mapping, Set
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

# Lead time (60) and target cover (90) are settings: LEAD_TIME_DAYS / TARGET_COVER_DAYS
# in .env, read through app.config. These are their defaults for the pure functions.
DEFAULT_LEAD_TIME_DAYS = 60
DEFAULT_TARGET_COVER_DAYS = 90
HISTORY_DAYS = 180

HALF_LIFE_WEEKS = 4  # a week 4 weeks ago counts half as much as last week
LOW_CONFIDENCE_DAYS = 30
STOCK_TAB_FORECAST_DAYS = 90
# Periods offered for sales totals and forecasts: days -> label.
PERIODS = {7: "7 days", 30: "30 days", 90: "3 months", 180: "6 months", 365: "1 year"}


HIGH, MEDIUM, LOW = "High", "Medium", "Low"


@dataclass(frozen=True)
class SalesRate:
    per_day: float
    days_used: int  # days in the window the rate is based on (out-of-stock days left out)
    confidence: str = LOW  # High / Medium / Low, see forecast_confidence()

    @property
    def low_confidence(self) -> bool:
        return self.confidence == LOW


NO_HISTORY = SalesRate(per_day=0.0, days_used=0, confidence=LOW)

# Confidence: four checks, 0-2 points each (8 at most).
STEADY_WEEK_MIN_DAYS = 4  # weeks with fewer in-stock days are too short to judge steadiness


def _points(value: float, good: float, ok: float, higher_is_better: bool = True) -> int:
    if higher_is_better:
        return 2 if value >= good else 1 if value >= ok else 0
    return 2 if value <= good else 1 if value <= ok else 0


def forecast_confidence(
    days_used: int, units: int, weekly_rates: list[float], out_of_stock_share: float
) -> str:
    """How far to trust the forecast: High, Medium or Low.

    - history: days of sales history used (90+ days: 2 points, 30+: 1)
    - volume: units sold in those days (100+: 2, 20+: 1)
    - steadiness: how much weekly sales vary; standard deviation / average
      (up to 0.5: 2, up to 1.0: 1; needs at least 2 full-ish weeks)
    - stockouts: share of the window out of stock (up to 10%: 2, up to 30%: 1)

    Under 30 days of history is always Low. 7-8 points is High, 4-6 Medium, 0-3 Low.
    """
    if days_used < LOW_CONFIDENCE_DAYS:
        return LOW
    score = _points(days_used, 90, LOW_CONFIDENCE_DAYS) + _points(units, 100, 20)
    mean = sum(weekly_rates) / len(weekly_rates) if weekly_rates else 0.0
    if len(weekly_rates) >= 2 and mean > 0:
        spread = (sum((r - mean) ** 2 for r in weekly_rates) / len(weekly_rates)) ** 0.5
        score += _points(spread / mean, 0.5, 1.0, higher_is_better=False)
    score += _points(out_of_stock_share, 0.10, 0.30, higher_is_better=False)
    return HIGH if score >= 7 else MEDIUM if score >= 4 else LOW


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
    window_days = stockout_days = 0
    day = end
    while day >= first:
        window_days += 1
        if day in out_of_stock:
            stockout_days += 1
        else:
            week = weeks[(end - day).days // 7]
            week[0] += daily_units.get(day, 0)
            week[1] += 1
        day -= timedelta(days=1)

    weighted = total_weight = 0.0
    days_used = units_used = 0
    for week, (units, days) in weeks.items():
        weight = 0.5 ** (week / HALF_LIFE_WEEKS)
        weighted += weight * units / days
        total_weight += weight
        days_used += days
        units_used += units
    per_day = weighted / total_weight if total_weight else 0.0

    confidence = forecast_confidence(
        days_used,
        units_used,
        [u / d for u, d in weeks.values() if d >= STEADY_WEEK_MIN_DAYS],
        stockout_days / window_days,
    )
    return SalesRate(per_day, days_used, confidence)


def forecast_units(per_day: float, days: int) -> int:
    """Units expected to sell in the next `days` days, rounded to a whole number."""
    return math.floor(per_day * days + 0.5)


# ---------------------------------------------------------------- seasonality

YEAR_DAYS = 364  # "the same time last year": 52 weeks back, so weekdays line up
SEASONAL_BASE_DAYS = HISTORY_DAYS  # last year's base period: the 180 days before the window
SEASONAL_MAX_YEARS = 5
SEASONAL_MIN_UNITS = 20  # last year's base period needs this many units to mean anything
SEASONAL_MIN_FACTOR, SEASONAL_MAX_FACTOR = 0.5, 2.5


@dataclass(frozen=True)
class Seasonality:
    factor: float  # applied to the base rate (1.0 = no seasonal adjustment)
    years_used: int  # past years that gave a usable comparison
    history_days: int  # days of sales history the SKU has
    last_year_units: int | None  # units sold in the same upcoming window a year ago
    last_year_daily: float | None  # ...as a daily average
    last_year_base_daily: float | None  # last year's daily rate in the 180-day base period
    capped: bool  # the raw factor was outside 0.5-2.5 and was limited

    @property
    def applied(self) -> bool:
        return self.years_used > 0


NO_SEASONALITY = Seasonality(1.0, 0, 0, None, None, None, False)


def _units_in(daily_units: Mapping[date, int], first: date, days: int) -> int:
    return sum(daily_units.get(first + timedelta(days=i), 0) for i in range(days))


def seasonal_factor(
    daily_units: Mapping[date, int],
    today: date,
    horizon_days: int,
    history_start: date | None,
    base_days: int = SEASONAL_BASE_DAYS,
    max_years: int = SEASONAL_MAX_YEARS,
) -> Seasonality:
    """How much busier (or quieter) the next `horizon_days` usually are than the last 180.

    For each past year k (up to 5): last year's daily rate in the same upcoming window ÷
    last year's daily rate in the same 180-day base period. Years are averaged with recent
    ones counting more (each older year half as much), then capped to 0.5-2.5. A year only
    counts when its base period is covered by sales history and sold at least 20 units.
    No usable year: factor 1.0.
    """
    if history_start is None:
        return NO_SEASONALITY
    history_days = max((today - history_start).days, 0)
    weighted = total_weight = 0.0
    years_used = 0
    last_year: tuple[int, float, float] | None = None

    for k in range(1, max_years + 1):
        window_start = today - timedelta(days=YEAR_DAYS * k)
        base_start = window_start - timedelta(days=base_days)
        if base_start < history_start:
            break  # no history that far back
        window_units = _units_in(daily_units, window_start, horizon_days)
        base_units = _units_in(daily_units, base_start, base_days)
        if k == 1:
            last_year = (window_units, window_units / horizon_days, base_units / base_days)
        if base_units < SEASONAL_MIN_UNITS:
            continue  # too few sales that year to say anything
        factor = (window_units / horizon_days) / (base_units / base_days)
        weight = 0.5 ** (k - 1)
        weighted += weight * factor
        total_weight += weight
        years_used += 1

    if not years_used:
        raw, capped = 1.0, False
    else:
        raw = weighted / total_weight
        capped = not SEASONAL_MIN_FACTOR <= raw <= SEASONAL_MAX_FACTOR
    factor = min(max(raw, SEASONAL_MIN_FACTOR), SEASONAL_MAX_FACTOR)
    return Seasonality(
        factor=factor,
        years_used=years_used,
        history_days=history_days,
        last_year_units=last_year[0] if last_year else None,
        last_year_daily=last_year[1] if last_year else None,
        last_year_base_daily=last_year[2] if last_year else None,
        capped=capped,
    )


def adjust_confidence(confidence: str, seasonality: Seasonality) -> str:
    """Confidence also needs a year-plus of history and a seasonal factor from enough data.

    High drops to Medium when no past year could be compared (so seasonal swings can't be
    allowed for), or when the factor had to be capped (an unusually extreme season).
    """
    if confidence == HIGH and (not seasonality.applied or seasonality.capped):
        return MEDIUM
    return confidence


@dataclass(frozen=True)
class Forecast:
    days: int
    base: SalesRate  # recency-weighted rate over the last 180 days
    seasonality: Seasonality
    units: int  # base rate × seasonal factor × days, rounded
    confidence: str

    @property
    def per_day(self) -> float:
        return self.base.per_day * self.seasonality.factor

    @property
    def low_confidence(self) -> bool:
        return self.confidence == LOW


def make_forecast(base: SalesRate, seasonality: Seasonality, days: int) -> Forecast:
    """Forecast = base rate × seasonal factor × days, rounded (PLAN.md section 8)."""
    return Forecast(
        days=days,
        base=base,
        seasonality=seasonality,
        units=forecast_units(base.per_day * seasonality.factor, days),
        confidence=adjust_confidence(base.confidence, seasonality),
    )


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


# ---------------------------------------------------------------- stock status (days of cover)

RED, ORANGE, GREEN = "red", "orange", "green"
STATUS_LABELS = {RED: "Order now", ORANGE: "Order soon", GREEN: "Healthy"}
# ORDER_NOW_DAYS / ORDER_SOON_DAYS in .env (app.config); these are their defaults.
DEFAULT_ORDER_NOW_DAYS = 10
DEFAULT_ORDER_SOON_DAYS = 60


def status_colour(days_left: float, order_now_days: int = DEFAULT_ORDER_NOW_DAYS,
                  order_soon_days: int = DEFAULT_ORDER_SOON_DAYS) -> str:
    """Order now (red) at order_now_days or fewer days of stock left, Order soon (orange) up to
    order_soon_days, Healthy (green) over that."""
    return RED if days_left <= order_now_days else ORANGE if days_left <= order_soon_days else GREEN
STATUS_DOTS = {RED: "🔴", ORANGE: "🟠", GREEN: "🟢"}


@dataclass(frozen=True)
class StockStatus:
    colour: str  # red / orange / green
    pipeline: int  # all stock we have or have coming
    days_left: float | None  # None when nothing has sold in the history window
    run_out: date | None
    order_by: date | None
    suggested_order: int
    no_recent_sales: bool
    check_manually: bool  # low-confidence forecast: the colour stands, but double-check

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.colour]

    @property
    def dot(self) -> str:
        return STATUS_DOTS[self.colour]


def pipeline_units(
    available: int, reserved: int, inbound: int, storage: int = 0, transit: int = 0, production: int = 0
) -> int:
    """Everything we have or have coming: Amazon stock, the storage unit, shipments on the
    way (not yet received) and units still to be made on In production orders."""
    return available + reserved + inbound + storage + transit + production


def stock_status(
    pipeline: int,
    rate: SalesRate,
    today: date,
    lead_time_days: int = DEFAULT_LEAD_TIME_DAYS,
    target_cover_days: int = DEFAULT_TARGET_COVER_DAYS,
    order_now_days: int = DEFAULT_ORDER_NOW_DAYS,
    order_soon_days: int = DEFAULT_ORDER_SOON_DAYS,
) -> StockStatus:
    """Option A, days of cover (PLAN.md section 8).

    - days left = pipeline ÷ daily sales rate
    - red at 10 days or fewer, orange up to 60, green over 60 (status_colour)
    - run-out = today + days left; order by = run-out − lead time
    - suggested order = rate × (lead time + target cover) − pipeline, at least 0, rounded up
    - nothing sold in the history window: green, "no recent sales"
    - low-confidence forecast: same colour, plus "check manually"
    """
    pipeline = max(pipeline, 0)
    if rate.per_day <= 0:
        return StockStatus(GREEN, pipeline, None, None, None, 0, no_recent_sales=True, check_manually=False)

    days_left = pipeline / rate.per_day
    colour = status_colour(days_left, order_now_days, order_soon_days)
    run_out = today + timedelta(days=math.floor(days_left))
    needed = rate.per_day * (lead_time_days + target_cover_days) - pipeline
    # The small tolerance stops float noise (e.g. 30.000000001) rounding up a whole unit.
    suggested = max(0, math.ceil(needed - 1e-9))
    return StockStatus(
        colour=colour,
        pipeline=pipeline,
        days_left=days_left,
        run_out=run_out,
        order_by=run_out - timedelta(days=lead_time_days),
        suggested_order=suggested,
        no_recent_sales=False,
        check_manually=rate.low_confidence,
    )
