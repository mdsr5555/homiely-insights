"""Sales figures and forecast inputs read from the database (PLAN.md section 8).

Sales figures (Units sold, trends) are per marketplace. Forecasts, days left, run-out dates
and suggested orders use every marketplace combined, per master product: Amazon UK, Amazon
France and eBay (TikTok Shop when it's added); see group_forecasts.
"""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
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
from app.services.stock import StockLevels, latest_stock, total_by_marketplace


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
    """sku_id -> day -> units, every marketplace and channel combined (the forecast uses them all)."""
    result: dict[int, dict[date, int]] = defaultdict(dict)
    for sku_id, day, units in session.execute(
        select(DailySales.sku_id, DailySales.date, func.sum(DailySales.units))
        .where(DailySales.sku_id.in_(sku_ids), DailySales.date >= since)
        .group_by(DailySales.sku_id, DailySales.date)
    ):
        result[sku_id][day] = int(units or 0)
    return result


def _first_sales(session: Session, sku_ids: Sequence[int]) -> dict[int, date]:
    return dict(
        session.execute(
            select(DailySales.sku_id, func.min(DailySales.date))
            .where(DailySales.sku_id.in_(sku_ids), DailySales.units > 0)
            .group_by(DailySales.sku_id)
        ).all()
    )


def _sales_data_start(session: Session) -> date | None:
    """The earliest day we have any sales data for (after backfill: about a year ago)."""
    return session.scalar(select(func.min(DailySales.date)))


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


def units_by_sku(session: Session, marketplace: str, first: date, last: date) -> dict[int, int]:
    """sku_id -> Amazon units sold in one marketplace from `first` to `last` (both included), every
    SKU that sold there (archived ones left out): e.g. the Overview's Amazon France best sellers."""
    return {sku_id: int(units or 0) for sku_id, units in session.execute(
        select(DailySales.sku_id, func.sum(DailySales.units))
        .join(Sku, Sku.id == DailySales.sku_id)
        .where(DailySales.marketplace == marketplace, DailySales.channel == "amazon", Sku.archived.is_(False),
               DailySales.date >= first, DailySales.date <= last)
        .group_by(DailySales.sku_id))}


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


# ---------------------------------------------------------------- forecasts: every marketplace combined

MARKET_LABELS = {"UK": "Amazon UK", "FR": "Amazon France"}
EBAY_LABEL = "eBay"


@dataclass(frozen=True)
class GroupForecast:
    """One master product's (or, without one, one barcode pool's) forecast from every
    marketplace's sales combined."""

    rate: SalesRate  # the combined base rate
    forecast: Forecast
    split: dict[str, int]  # "Amazon UK" / "Amazon France" / "eBay" -> units in the last HISTORY_DAYS
    split_recent: dict[str, int]  # the same, last 30 days

    @property
    def per_day(self) -> float:
        return self.forecast.per_day


SPLIT_RECENT_DAYS = 30


def group_forecasts(
    session: Session, groups: Mapping[Any, tuple[Sequence[int], int | None]], today: date, days: int
) -> dict[Any, GroupForecast]:
    """key -> the forecast for the next `days` days of a group of Amazon SKUs (all one master
    product's, or one barcode pool's) plus, given its master product, its eBay sales: one daily
    series of every marketplace's units, then the usual base rate × seasonal factor.

    groups: key -> (Amazon SKU ids, master product id or None). Out-of-stock days are those
    every one of its SKUs ended out of stock in the main marketplace (where stock is tracked)."""
    since = today - timedelta(days=YEAR_DAYS * SEASONAL_MAX_YEARS + SEASONAL_BASE_DAYS + 1)
    sku_ids = sorted({i for ids, _ in groups.values() for i in ids})
    by_market: dict[int, dict[str, dict[date, int]]] = defaultdict(lambda: defaultdict(dict))
    for sku_id, market, day, units in session.execute(
        select(DailySales.sku_id, DailySales.marketplace, DailySales.date, func.sum(DailySales.units))
        .where(DailySales.sku_id.in_(sku_ids or [-1]), DailySales.date >= since)
        .group_by(DailySales.sku_id, DailySales.marketplace, DailySales.date)
    ):
        by_market[sku_id][market][day] = int(units or 0)
    first_sales = _first_sales(session, sku_ids) if sku_ids else {}
    amazon_start = _sales_data_start(session)
    stockouts = out_of_stock_days(session, sku_ids, today - timedelta(days=HISTORY_DAYS)) if sku_ids else {}
    from app.services import ebay

    product_ids = sorted({p for _, p in groups.values() if p is not None})
    ebay_daily, ebay_start = ebay.daily_units(session, product_ids, since, today) if product_ids else ({}, None)

    result = {}
    for key, (ids, product_id) in groups.items():
        series: dict[str, dict[date, int]] = defaultdict(lambda: defaultdict(int))
        for sku_id in ids:
            for market, daily in by_market.get(sku_id, {}).items():
                for day, units in daily.items():
                    series[MARKET_LABELS.get(market, f"Amazon {market}")][day] += units
        for day, units in (ebay_daily.get(product_id, {}) if product_id is not None else {}).items():
            series[EBAY_LABEL][day] += units
        combined: dict[date, int] = defaultdict(int)
        for daily in series.values():
            for day, units in daily.items():
                combined[day] += units
        # History starts when we have sales data (Amazon's, or eBay's for an eBay-only product)
        # AND the product had made its first sale.
        firsts = [first_sales[i] for i in ids if i in first_sales]
        firsts += [min(d for d, u in series[EBAY_LABEL].items() if u > 0)] if any(series[EBAY_LABEL].values()) else []
        data_starts = [d for d in (amazon_start if ids else None, ebay_start if product_id is not None else None) if d]
        start = max(min(firsts), min(data_starts)) if firsts and data_starts else None
        out = set.intersection(*(stockouts.get(i, set()) for i in ids)) if ids else set()
        rate = sales_rate(combined, today, start, out)
        season = seasonal_factor(combined, today, days, start)
        window = today - timedelta(days=HISTORY_DAYS)
        recent = today - timedelta(days=SPLIT_RECENT_DAYS)
        labels = [*MARKET_LABELS.values(), *(l for l in series if l not in MARKET_LABELS.values() and l != EBAY_LABEL)]
        if product_id is not None:
            labels.append(EBAY_LABEL)
        result[key] = GroupForecast(
            rate=rate,
            forecast=make_forecast(rate, season, days),
            split={l: sum(u for d, u in series.get(l, {}).items() if window <= d < today) for l in labels},
            split_recent={l: sum(u for d, u in series.get(l, {}).items() if recent <= d < today) for l in labels},
        )
    return result


def amazon_pipeline_stock(levels_by_market: Mapping[str, StockLevels]) -> StockLevels:
    """Amazon stock in every marketplace together (each pool counted once): the forecast sells
    from all of them."""
    total = StockLevels()
    for levels in levels_by_market.values():
        total = total + levels
    return total


def status_for(pipeline: int, rate: SalesRate, today: date) -> StockStatus:
    """The stock status with the configured thresholds (ORDER_NOW_DAYS, ORDER_SOON_DAYS) and
    lead time / target cover."""
    s = get_settings()
    return stock_status(pipeline, rate, today, s.lead_time_days, s.target_cover_days, s.order_now_days, s.order_soon_days)


def forecast_groups(session: Session, skus: Sequence[Sku]) -> dict[int, tuple[list[int], int | None]]:
    """sku_id -> (the SKUs forecast together with it, its master product): every Amazon SKU of
    its master product; without one, the SKUs sharing its barcode (same stock)."""
    masters = {s.master_variant_id for s in skus if s.master_variant_id}
    by_master: dict[int, list[int]] = defaultdict(list)
    for sku_id, master in session.execute(
        select(Sku.id, Sku.master_variant_id).where(Sku.master_variant_id.in_(masters or {-1}), Sku.is_parent.is_(False))
    ):
        by_master[master].append(sku_id)
    fnskus = {s.fnsku for s in skus if s.fnsku and not s.master_variant_id}
    pools: dict[str, list[int]] = defaultdict(list)
    for sku_id, fnsku in session.execute(
        select(Sku.id, Sku.fnsku).where(Sku.fnsku.in_(fnskus or {""}), Sku.is_parent.is_(False))
    ):
        pools[fnsku].append(sku_id)
    groups = {}
    for sku in skus:
        if sku.master_variant_id:
            groups[sku.id] = (sorted(by_master[sku.master_variant_id] or [sku.id]), sku.master_variant_id)
        else:
            groups[sku.id] = (sorted(pools.get(sku.fnsku) or [sku.id]) if sku.fnsku else [sku.id], None)
    return groups


def sku_statuses(session: Session, skus: Sequence[Sku], today: date) -> dict[int, tuple[StockStatus, SalesRate]]:
    """sku_id -> (stock status, the combined sales rate) for each SKU (PLAN.md section 8).

    A SKU's status is its master product's: days left = everything we have or have coming for
    any of its SKUs (Amazon stock in every marketplace, storage, shipments on the way, In
    production orders) ÷ the combined sales rate of every marketplace (Amazon UK, Amazon France,
    eBay). Without a master product: the SKUs sharing its barcode (same stock), Amazon only.
    """
    groups = forecast_groups(session, skus)
    forecast_by_group = group_forecasts(session, {tuple(ids): (ids, p) for ids, p in groups.values()}, today, HISTORY_DAYS)
    all_ids = sorted({i for ids, _ in groups.values() for i in ids})
    production = production_units(session, all_ids)
    storage = storage_units(session, all_ids)
    transit = transit_units(session, all_ids)
    rows = latest_stock(session, all_ids)

    result = {}
    for sku in skus:
        ids, _ = groups[sku.id]
        rate = forecast_by_group[tuple(ids)].rate
        levels = amazon_pipeline_stock(total_by_marketplace(r for r in rows if r.sku_id in ids))
        pipeline = pipeline_units(
            levels.available,
            levels.reserved,
            levels.inbound,
            storage=sum(storage[i] for i in ids),
            transit=sum(transit[i] for i in ids),
            production=sum(production[i] for i in ids),
        )
        result[sku.id] = (status_for(pipeline, rate, today), rate)
    return result
