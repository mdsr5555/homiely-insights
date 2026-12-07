"""Amazon money data for the Profit & Loss report (services/amazon_finance.py, services/pnl.py).

    sync_finances          daily: the last 7 days of financial events (fees post late)
    backfill_finances [n]  by hand, once: the last n months (default 24, at most 24)
    sync_settlements       daily: settlement reports created in the last 90 days
    sync_fee_estimates     daily: Product Fees API estimates for SKUs that sold recently
    sync_usd_rates         daily, every environment: USD -> GBP since the first shipment, for
                           Products -> Product cost and landed costs in Profit & Loss

Each day is read whole and replaces what was stored for it, so running any of these again is
safe. EUR amounts are converted to GBP at the ECB rate of the posting day (amazon_fx_rates).
"""
import logging
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, time as day_time, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select

from app.amazon_finance_models import AmazonFeeEstimate, AmazonFinancialEvent, AmazonFxRate, AmazonSettlement, AmazonSettlementLine
from app.db import session_scope
from app.models import DailySales, PurchaseOrder, Shipment, Sku
from app.services import amazon_finance as af
from app.services.sales import local_today

log = logging.getLogger(__name__)

SYNC_DAYS = 7
BACKFILL_MAX_MONTHS = 24
SETTLEMENT_DAYS = 90
ESTIMATE_DAYS = 14
DAY_PAUSE_SECONDS = 2.1  # listFinancialEvents allows about one request every two seconds


def ensure_rates(session, currency: str, first: date, last: date, fetch=None) -> dict[date, Decimal]:
    """The stored daily rates for currency -> GBP covering first..last, fetching any missing."""
    fetch = fetch or af.fetch_rates
    start = first - timedelta(days=10)  # the rate before a weekend or holiday
    stored = {r.date: r.rate_to_gbp for r in session.scalars(
        select(AmazonFxRate).where(AmazonFxRate.currency == currency, AmazonFxRate.date >= start, AmazonFxRate.date <= last))}
    try:
        af.rate_on(stored, last)
        af.rate_on(stored, first)
        covered = True
    except LookupError:
        covered = False
    if not covered or any(day not in stored for day in _working_days(first, min(last, local_today() - timedelta(days=1)))):
        fetched = fetch(currency, start, last)
        # The rates service also returns the working day before `start` when it falls on a weekend or
        # holiday (e.g. Friday for a Saturday start): that day may be stored already, outside the
        # range read above. Days already stored are kept, never added twice.
        missing = [day for day in fetched if day not in stored]
        already = set(session.scalars(select(AmazonFxRate.date).where(
            AmazonFxRate.currency == currency, AmazonFxRate.date.in_(missing)))) if missing else set()
        for day in missing:
            if day in already:
                stored[day] = session.scalar(select(AmazonFxRate.rate_to_gbp).where(
                    AmazonFxRate.currency == currency, AmazonFxRate.date == day))
            else:
                session.add(AmazonFxRate(currency=currency, date=day, rate_to_gbp=fetched[day], source="ECB"))
                stored[day] = fetched[day]
        session.flush()
    return stored


def _working_days(first: date, last: date) -> list[date]:
    days, day = [], first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def store_day(session, day: date, lines: list[af.Line], rates_for: Callable[[str], dict[date, Decimal]]) -> int:
    """Replace one UTC day's events with `lines` (converted to GBP, linked to our SKUs)."""
    start = datetime.combine(day, day_time(0), tzinfo=UTC)
    session.execute(delete(AmazonFinancialEvent).where(AmazonFinancialEvent.posted_at >= start,
                                                       AmazonFinancialEvent.posted_at < start + timedelta(days=1))
                    .execution_options(synchronize_session=False))
    for stale in [obj for obj in session.identity_map.values() if isinstance(obj, AmazonFinancialEvent)]:
        session.expunge(stale)  # deleted in the database just now
    codes = {line.seller_sku for line in lines if line.seller_sku}
    skus = {s.seller_sku: s.id for s in session.scalars(select(Sku).where(Sku.seller_sku.in_(codes)))} if codes else {}
    for line in lines:
        posted = af.local_date(line.posted_at)
        if line.currency == "GBP":
            rate = Decimal("1")
        else:
            rate, _ = af.rate_on(rates_for(line.currency), line.posted_at.date())
        session.add(AmazonFinancialEvent(
            posted_at=line.posted_at, posted_date=posted, marketplace=line.marketplace, event_type=line.event_type,
            category=line.category, charge_type=line.charge_type[:80], order_id=line.order_id,
            seller_sku=line.seller_sku, sku_id=skus.get(line.seller_sku), quantity=line.quantity,
            amount=line.amount, currency=line.currency, fx_rate=rate, amount_gbp=af.to_gbp(line.amount, rate)))
    return len(lines)


def sync_days(days: list[date], read: Callable[[date], list[af.Line]] | None = None,
              sleep: Callable[[float], None] = time.sleep) -> int:
    read = read or (lambda day: list(af.iter_day_events(day)))
    rows = 0
    for n, day in enumerate(days):
        if n:
            sleep(DAY_PAUSE_SECONDS)
        lines = read(day)
        with session_scope() as session:
            cache: dict[str, dict[date, Decimal]] = {}

            def rates_for(currency: str) -> dict[date, Decimal]:
                if currency not in cache:
                    cache[currency] = ensure_rates(session, currency, day, day)
                return cache[currency]
            rows += store_day(session, day, lines, rates_for)
        log.info("finances %s: %s money lines", day, len(lines))
    return rows


def _sync_finances() -> int:
    today = datetime.now(UTC).date()
    return sync_days([today - timedelta(days=n) for n in range(SYNC_DAYS, -1, -1)])


def _backfill_finances(months: int = BACKFILL_MAX_MONTHS) -> int:
    months = max(1, min(int(months), BACKFILL_MAX_MONTHS))
    today = datetime.now(UTC).date()
    days = [today - timedelta(days=n) for n in range(SYNC_DAYS + 1, months * 31)]  # newest first
    rows = sync_days(days)
    print(f"Finances loaded back to {days[-1]}: {rows} money lines")
    return rows


def store_settlement(session, report_id: str, settlement: af.Settlement) -> AmazonSettlement:
    row = session.scalar(select(AmazonSettlement).where(AmazonSettlement.settlement_id == settlement.settlement_id))
    if row is None:
        row = AmazonSettlement(settlement_id=settlement.settlement_id)
        session.add(row)
    row.start_at, row.end_at, row.deposit_date = settlement.start_at, settlement.end_at, settlement.deposit_date
    row.total_amount, row.currency, row.report_id = settlement.total_amount, settlement.currency, report_id
    row.marketplace = af.settlement_marketplace(settlement.marketplace_name, settlement.currency)
    row.fetched_at = datetime.now(UTC)
    row.lines.clear()
    session.flush()
    row.lines.extend(AmazonSettlementLine(**line) for line in settlement.lines)
    return row


def _sync_settlements(days: int = SETTLEMENT_DAYS, reports=None) -> int:
    reports = reports if reports is not None else af.fetch_settlement_reports(datetime.now(UTC) - timedelta(days=days))
    count = 0
    for report_id, text in reports:
        settlement = af.parse_settlement(text)
        if settlement is None:
            log.warning("Settlement report %s could not be read", report_id)
            continue
        with session_scope() as session:
            store_settlement(session, report_id, settlement)
        count += 1
    return count


def _sync_fee_estimates(estimate=None) -> int:
    """Fee estimates for every SKU sold in the last 14 days, at its recent average price."""
    estimate = estimate or af.fetch_fee_estimate
    since = local_today() - timedelta(days=ESTIMATE_DAYS)
    with session_scope() as session:
        rows = session.execute(
            select(Sku.seller_sku, DailySales.marketplace, DailySales.currency,
                   func.sum(DailySales.revenue), func.sum(DailySales.units))
            .join(Sku, Sku.id == DailySales.sku_id)
            .where(DailySales.channel == "amazon", DailySales.date >= since, DailySales.units > 0)
            .group_by(Sku.seller_sku, DailySales.marketplace, DailySales.currency)).all()
    done = 0
    for seller_sku, marketplace, currency, revenue, units in rows:
        price = (Decimal(revenue) / units).quantize(Decimal("0.01"))
        error, fees = None, (Decimal("0"),) * 3
        try:
            fees = estimate(seller_sku, marketplace, price, currency)
        except Exception as exc:  # one SKU failing (e.g. not FBA) never stops the rest
            error = f"{type(exc).__name__}: {exc}"[:500]
        with session_scope() as session:
            row = session.scalar(select(AmazonFeeEstimate).where(AmazonFeeEstimate.seller_sku == seller_sku,
                                                                 AmazonFeeEstimate.marketplace == marketplace))
            if row is None:
                row = AmazonFeeEstimate(seller_sku=seller_sku, marketplace=marketplace)
                session.add(row)
            row.price, row.currency, row.error, row.fetched_at = price, currency, error, datetime.now(UTC)
            if error is None:
                row.referral_fee, row.fba_fee, row.other_fees = fees
            elif row.referral_fee is None:
                row.referral_fee = row.fba_fee = row.other_fees = Decimal("0")
        done += error is None
    return done


def _run(name, work):
    from worker.jobs import _run_job
    return _run_job(name, work)


def _sync_usd_rates(fetch=None) -> int:
    """USD -> GBP at the ECB rate for every working day from the first shipment (or order) to today
    (stored with the other rates; only the missing ones are fetched), and CNY -> GBP from the first
    CNY order (orders' VAT and miscellaneous charges in another currency). Pages only read them,
    so they never wait on the ECB."""
    with session_scope() as session:
        today = local_today()
        first = session.scalar(select(func.min(Shipment.created_at)))
        first_order = session.scalar(select(func.min(PurchaseOrder.order_date)))
        start = min([d for d in (first.date() if first else None, first_order, today) if d is not None])
        found = len(ensure_rates(session, "USD", start, today, fetch=fetch))  # (it also reads the 10 days before)
        first_cny = session.scalar(select(func.min(PurchaseOrder.order_date)).where(PurchaseOrder.currency == "CNY"))
        if first_cny is not None:
            ensure_rates(session, "CNY", min(first_cny, today), today, fetch=fetch)
        return found


def sync_finances() -> bool:
    return _run("sync_finances", _sync_finances)


def backfill_finances(months: int = BACKFILL_MAX_MONTHS) -> bool:
    return _run("backfill_finances", lambda: _backfill_finances(months))


def sync_settlements() -> bool:
    return _run("sync_settlements", _sync_settlements)


def sync_fee_estimates() -> bool:
    return _run("sync_fee_estimates", _sync_fee_estimates)


def sync_usd_rates() -> bool:
    return _run("sync_usd_rates", _sync_usd_rates)
