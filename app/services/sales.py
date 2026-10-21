"""Sales figures and forecast inputs read from the database (PLAN.md section 8).

Sales and forecasts use the first enabled marketplace (UK for now) and every sales channel
combined (only Amazon is synced so far).
"""
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import CHANNELS, DailySales, InventorySnapshot, Sku
from app.services.forecast import (
    HISTORY_DAYS,
    PERIODS,
    SEASONAL_BASE_DAYS,
    SEASONAL_MAX_YEARS,
    YEAR_DAYS,
    Forecast,
    SalesRate,
    StockStatus,
    make_forecast,
    pipeline_units,
    sales_rate,
    seasonal_factor,
    stock_status,
)
from app.services.orders import production_units
from app.services.shipments import storage_units, transit_units
from app.services.stock import StockLevels, latest_stock, stock_by_sku


def primary_marketplace() -> str:
    return get_settings().marketplaces[0]


def local_today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def sales_by_channel(
    session: Session, sku_ids: Sequence[int], today: date
) -> dict[int, dict[str, dict[int, int]]]:
    """sku_id -> channel -> {7: units, 30: units, ...}: units sold in the last N days, today
    included, for every channel (zeros for channels with no sales), and "amazon_fr": Amazon
    France's (its own row; the main marketplace's figures and forecasts leave it out)."""
    totals = {
        sku_id: {channel: dict.fromkeys(PERIODS, 0) for channel in (*CHANNELS, "amazon_fr")} for sku_id in sku_ids
    }
    since = today - timedelta(days=max(PERIODS) - 1)
    # Amazon France: its own row (Units sold), never in the UK figures below.
    for sku_id, day, units in session.execute(
        select(DailySales.sku_id, DailySales.date, DailySales.units).where(
            DailySales.sku_id.in_(sku_ids), DailySales.channel == "amazon", DailySales.marketplace == "FR",
            DailySales.date >= since)
    ):
        for period in PERIODS:
            if day > today - timedelta(days=period):
                totals[sku_id]["amazon_fr"][period] += units
    rows = session.execute(
        select(DailySales.sku_id, DailySales.channel, DailySales.date, DailySales.units).where(
            DailySales.sku_id.in_(sku_ids),
            DailySales.marketplace == primary_marketplace(),
            DailySales.date >= since,
        )
    )
    for sku_id, channel, day, units in rows:
        for period in PERIODS:
            if day > today - timedelta(days=period):
                totals[sku_id][channel][period] += units
    return totals


def sales_totals(session: Session, sku_ids: Sequence[int], today: date) -> dict[int, dict[int, int]]:
    """sku_id -> {7: units, 30: units, ...}: all channels combined, today included."""
    by_channel = sales_by_channel(session, sku_ids, today)
    return {
        sku_id: {p: sum(channels[c][p] for c in CHANNELS) for p in PERIODS}
        for sku_id, channels in by_channel.items()
    }


def _daily_units(session: Session, sku_ids: Sequence[int], since: date) -> dict[int, dict[date, int]]:
    """sku_id -> day -> units, all channels combined (the forecast uses every channel)."""
    result: dict[int, dict[date, int]] = defaultdict(dict)
    for sku_id, day, units in session.execute(
        select(DailySales.sku_id, DailySales.date, func.sum(DailySales.units))
        .where(
            DailySales.sku_id.in_(sku_ids),
            DailySales.marketplace == primary_marketplace(),
            DailySales.date >= since,
        )
        .group_by(DailySales.sku_id, DailySales.date)
    ):
        result[sku_id][day] = int(units or 0)
    return result


def _first_sales(session: Session, sku_ids: Sequence[int]) -> dict[int, date]:
    return dict(
        session.execute(
            select(DailySales.sku_id, func.min(DailySales.date))
            .where(
                DailySales.sku_id.in_(sku_ids),
                DailySales.marketplace == primary_marketplace(),
                DailySales.units > 0,
            )
            .group_by(DailySales.sku_id)
        ).all()
    )


def _sales_data_start(session: Session) -> date | None:
    """The earliest day we have any sales data for (after backfill: about a year ago)."""
    return session.scalar(
        select(func.min(DailySales.date)).where(DailySales.marketplace == primary_marketplace())
    )


def out_of_stock_days(
    session: Session, sku_ids: Sequence[int], since: date
) -> dict[int, set[date]]:
    """Days a SKU ended out of stock (last snapshot of the day had fulfillable = 0).

    Only days with inventory history count; before that, nothing is excluded.
    """
    zone = ZoneInfo(get_settings().timezone)
    start = datetime.combine(since, datetime.min.time(), tzinfo=zone)
    last_of_day: dict[tuple[int, date], int] = {}
    for sku_id, captured_at, fulfillable in session.execute(
        select(InventorySnapshot.sku_id, InventorySnapshot.captured_at, InventorySnapshot.fulfillable)
        .where(
            InventorySnapshot.sku_id.in_(sku_ids),
            InventorySnapshot.marketplace == primary_marketplace(),
            InventorySnapshot.captured_at >= start,
        )
        .order_by(InventorySnapshot.captured_at)
    ):
        if captured_at.tzinfo is None:  # SQLite (tests) stores naive UTC
            captured_at = captured_at.replace(tzinfo=UTC)
        last_of_day[(sku_id, captured_at.astimezone(zone).date())] = fulfillable

    result: dict[int, set[date]] = defaultdict(set)
    for (sku_id, day), fulfillable in last_of_day.items():
        if fulfillable == 0:
            result[sku_id].add(day)
    return result


def sales_rates(session: Session, sku_ids: Sequence[int], today: date) -> dict[int, SalesRate]:
    """The forecast's daily sales rate for each SKU (PLAN.md section 8)."""
    since = today - timedelta(days=HISTORY_DAYS)
    units = _daily_units(session, sku_ids, since)
    first_sales = _first_sales(session, sku_ids)
    data_start = _sales_data_start(session)
    stockouts = out_of_stock_days(session, sku_ids, since)

    rates = {}
    for sku_id in sku_ids:
        first = first_sales.get(sku_id)
        # History starts when we have sales data AND the SKU had made its first sale.
        start = max(first, data_start) if first and data_start else None
        rates[sku_id] = sales_rate(units.get(sku_id, {}), today, start, stockouts.get(sku_id, set()))
    return rates


def sales_history_start(session: Session) -> date | None:
    """The first day of sales data we hold (how far back the backfill reached)."""
    return _sales_data_start(session)


def forecasts(
    session: Session, sku_ids: Sequence[int], today: date, days: int
) -> dict[int, Forecast]:
    """Each SKU's forecast for the next `days` days: base rate × seasonal factor × days.

    The base rate is the recency-weighted 180-day rate (sales_rates); the seasonal factor
    compares the same window in past years with their 180-day base periods (PLAN.md 8).
    """
    rates = sales_rates(session, sku_ids, today)
    since = today - timedelta(days=YEAR_DAYS * SEASONAL_MAX_YEARS + SEASONAL_BASE_DAYS + 1)
    history = _daily_units(session, sku_ids, since)
    first_sales = _first_sales(session, sku_ids)
    data_start = _sales_data_start(session)
    result = {}
    for sku_id in sku_ids:
        first = first_sales.get(sku_id)
        start = max(first, data_start) if first and data_start else None
        season = seasonal_factor(history.get(sku_id, {}), today, days, start)
        result[sku_id] = make_forecast(rates[sku_id], season, days)
    return result


def pool_skus(session: Session, sku: Sku) -> list[Sku]:
    """This SKU plus any SKUs sharing its FNSKU: they sell from the same stock."""
    if not sku.fnsku:
        return [sku]
    return list(
        session.scalars(
            select(Sku).where(Sku.fnsku == sku.fnsku, Sku.is_parent.is_(False)).order_by(Sku.id)
        )
    )


def latest_snapshot(session: Session, sku_id: int) -> InventorySnapshot | None:
    return session.scalar(
        select(InventorySnapshot)
        .where(
            InventorySnapshot.sku_id == sku_id,
            InventorySnapshot.marketplace == primary_marketplace(),
        )
        .order_by(InventorySnapshot.captured_at.desc(), InventorySnapshot.id.desc())
    )


def units_between(session: Session, sku_ids: Sequence[int], first: date, last: date) -> dict[int, int]:
    """sku_id -> units sold from `first` to `last` (both included)."""
    totals: dict[int, int] = dict.fromkeys(sku_ids, 0)
    for sku_id, units in session.execute(
        select(DailySales.sku_id, func.sum(DailySales.units))
        .where(
            DailySales.sku_id.in_(sku_ids),
            DailySales.marketplace == primary_marketplace(),
            DailySales.date >= first,
            DailySales.date <= last,
        )
        .group_by(DailySales.sku_id)
    ):
        totals[sku_id] = int(units or 0)
    return totals


def daily_series(
    session: Session, sku_ids: Sequence[int], first: date, last: date, metric: str = "units"
) -> list[tuple[date, float]]:
    """Units (or sales revenue) per day across these SKUs and all channels, every day from
    `first` to `last` (zeros included). metric: "units" or "sales"."""
    column = DailySales.units if metric == "units" else DailySales.revenue
    by_day = dict(
        session.execute(
            select(DailySales.date, func.sum(column))
            .where(
                DailySales.sku_id.in_(sku_ids),
                DailySales.marketplace == primary_marketplace(),
                DailySales.date >= first,
                DailySales.date <= last,
            )
            .group_by(DailySales.date)
        ).all()
    )
    days = (last - first).days + 1
    cast = int if metric == "units" else float
    return [(d, cast(by_day.get(d) or 0)) for d in (first + timedelta(days=i) for i in range(days))]


def sku_statuses(session: Session, skus: Sequence[Sku], today: date) -> dict[int, tuple[StockStatus, SalesRate]]:
    """sku_id -> (stock status, the SKU's own sales rate) for each SKU (PLAN.md section 8).

    SKUs sharing an FNSKU share one pile of stock, so days left uses the combined sales rate
    of every SKU on that FNSKU (the shared-barcode rule). The pipeline includes units on
    storage, shipments on the way and In production orders for any SKU in that pool.
    """
    settings = get_settings()
    primary = primary_marketplace()
    fnskus = {s.fnsku for s in skus if s.fnsku}
    pools: dict[str, list[int]] = defaultdict(list)
    if fnskus:
        for sku_id, fnsku in session.execute(
            select(Sku.id, Sku.fnsku).where(Sku.fnsku.in_(fnskus), Sku.is_parent.is_(False))
        ):
            pools[fnsku].append(sku_id)
    all_ids = sorted({s.id for s in skus} | {i for ids in pools.values() for i in ids})
    rates = sales_rates(session, all_ids, today)
    production = production_units(session, all_ids)
    storage = storage_units(session, all_ids)
    transit = transit_units(session, all_ids)
    stock = stock_by_sku(latest_stock(session, [s.id for s in skus]))

    result = {}
    for sku in skus:
        own = rates[sku.id]
        members = pools.get(sku.fnsku, [sku.id]) if sku.fnsku else [sku.id]
        pool_rate = SalesRate(sum(rates[i].per_day for i in members), own.days_used, own.confidence)
        levels = stock.get(sku.id, {}).get(primary, StockLevels())
        pipeline = pipeline_units(
            levels.available,
            levels.reserved,
            levels.inbound,
            storage=sum(storage[i] for i in members),
            transit=sum(transit[i] for i in members),
            production=sum(production[i] for i in members),
        )
        status = stock_status(
            pipeline, pool_rate, today, settings.lead_time_days, settings.target_cover_days
        )
        result[sku.id] = (status, own)
    return result
