"""Sales figures and forecast inputs read from the database (PLAN.md section 8).

Sales and forecasts use the first enabled marketplace (UK for now).
"""
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import DailySales, InventorySnapshot, Sku
from app.services.forecast import HISTORY_DAYS, PERIODS, SalesRate, sales_rate



def primary_marketplace() -> str:
    return get_settings().marketplaces[0]


def local_today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def sales_totals(session: Session, sku_ids: Sequence[int], today: date) -> dict[int, dict[int, int]]:
    """sku_id -> {7: units, 30: units, ...}: units sold in the last N days, today included."""
    totals = {sku_id: dict.fromkeys(PERIODS, 0) for sku_id in sku_ids}
    since = today - timedelta(days=max(PERIODS) - 1)
    rows = session.execute(
        select(DailySales.sku_id, DailySales.date, DailySales.units).where(
            DailySales.sku_id.in_(sku_ids),
            DailySales.marketplace == primary_marketplace(),
            DailySales.date >= since,
        )
    )
    for sku_id, day, units in rows:
        for period in PERIODS:
            if day > today - timedelta(days=period):
                totals[sku_id][period] += units
    return totals


def _daily_units(session: Session, sku_ids: Sequence[int], since: date) -> dict[int, dict[date, int]]:
    result: dict[int, dict[date, int]] = defaultdict(dict)
    for sku_id, day, units in session.execute(
        select(DailySales.sku_id, DailySales.date, DailySales.units).where(
            DailySales.sku_id.in_(sku_ids),
            DailySales.marketplace == primary_marketplace(),
            DailySales.date >= since,
        )
    ):
        result[sku_id][day] = units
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
