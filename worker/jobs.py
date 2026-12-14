"""Background jobs. Run one by hand with: python -m worker.jobs sync_inventory"""
import logging
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sp_api.base.exceptions import SellingApiBadRequestException
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import (
    AMAZON_DESTINATIONS,
    TRANSIT_STATUSES,
    AmazonOrderMarket,
    AmazonReturn,
    DailySales,
    DdpDestination,
    InventorySnapshot,
    PurchaseOrder,
    Shipment,
    ShipmentLeg,
    Sku,
    SyncRun,
)
from app.services import (amazon, amazon_inbound, inventory_health, listing_health, lost_damaged, ranking, returns, sales_traffic,
                          search_brand)
from app.services.shipments import destination_marketplace

log = logging.getLogger(__name__)

SNAPSHOT_FULL_HISTORY_DAYS = 7


def _run_job(name: str, work: Callable[[], int]) -> bool:
    """Run a job, recording it in sync_runs. Never raises, so the worker keeps going."""
    run_id: int | None = None
    try:
        with session_scope() as session:
            run = SyncRun(job=name, started_at=datetime.now(UTC), status="running")
            session.add(run)
            session.flush()
            run_id = run.id
    except Exception:
        log.exception("Could not record start of %s (has `alembic upgrade head` been run?)", name)

    status, rows, error = "success", None, None
    try:
        rows = work()
        log.info("%s finished: %s rows", name, rows)
    except Exception as exc:
        status, error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
        log.exception("%s failed", name)

    if run_id is not None:
        try:
            with session_scope() as session:
                run = session.get(SyncRun, run_id)
                run.finished_at = datetime.now(UTC)
                run.status, run.rows, run.error = status, rows, error
        except Exception:
            log.exception("Could not record end of %s", name)
    return status == "success"


def _upsert_skus(
    session: Session,
    rows: list[dict[str, Any]],
    fields: tuple[str, ...],
    fill_only: tuple[str, ...] = (),
) -> dict[str, Sku]:
    """Make sure every seller SKU exists, updating `fields` from Amazon when present.

    `fill_only` fields are only set when the SKU doesn't have a value yet. The listings
    report is the one source allowed to change a SKU's ASIN; inventory and orders only
    fill it in, so they can never swap a SKU onto another product's ASIN (and image).
    """
    codes = {r["seller_sku"] for r in rows}
    existing = {
        s.seller_sku: s for s in session.scalars(select(Sku).where(Sku.seller_sku.in_(codes)))
    }
    for r in rows:
        sku = existing.get(r["seller_sku"])
        if sku is None:
            sku = Sku(seller_sku=r["seller_sku"])
            session.add(sku)
            existing[sku.seller_sku] = sku
        for field in fields:
            if r.get(field):
                setattr(sku, field, r[field])
        for field in fill_only:
            if r.get(field) and not getattr(sku, field):
                setattr(sku, field, r[field])
    session.flush()
    return existing


def prune_snapshots(session: Session, now: datetime) -> int:
    """Older than 7 days, keep only the last snapshot per SKU, marketplace and UK day."""
    result = session.execute(
        text(
            """
            DELETE FROM inventory_snapshots WHERE id IN (
              SELECT id FROM (
                SELECT id, row_number() OVER (
                  PARTITION BY sku_id, marketplace, (captured_at AT TIME ZONE :tz)::date
                  ORDER BY captured_at DESC, id DESC
                ) AS rn
                FROM inventory_snapshots
                WHERE captured_at < :cutoff
              ) ranked WHERE rn > 1
            )
            """
        ),
        {"tz": get_settings().timezone, "cutoff": now - timedelta(days=SNAPSHOT_FULL_HISTORY_DAYS)},
    )
    return result.rowcount


def refresh_catalog(only_unchecked: bool) -> int:
    """Look up ASINs in the catalog: flag parents (so they never appear) and store images.

    Returns the number of ASINs looked up.
    """
    marketplace = get_settings().marketplaces[0]
    with session_scope() as session:
        skus = session.scalars(select(Sku).where(Sku.asin.is_not(None))).all()
        targets = sorted(
            {s.asin for s in skus if not only_unchecked or s.catalog_checked_at is None}
        )

    infos: dict[str, amazon.CatalogInfo] = {}
    if targets:
        for item in amazon.fetch_catalog_items(targets, marketplace):
            info = amazon.parse_catalog_item(item, marketplace)
            infos[info.asin] = info

    now = datetime.now(UTC)
    with session_scope() as session:
        skus = session.scalars(select(Sku).where(Sku.asin.is_not(None))).all()
        for sku in skus:
            if sku.asin in targets:
                info = infos.get(sku.asin)
                sku.parent_asin = info.parent_asin if info else None
                sku.is_parent = bool(info and info.is_parent)
                if info:
                    # Always this ASIN's own UK MAIN image, or none: never keep an old
                    # picture (e.g. from a previous ASIN) when the catalog has no image.
                    sku.image_url = info.image_url
                if info and info.gtin:
                    sku.gtin, sku.gtin_type = info.gtin, info.gtin_type
                if info:
                    # Colour and size for the purchase agreement (cleared if Amazon has none).
                    sku.colour, sku.size, sku.material = info.colour, info.size, info.material
                sku.catalog_checked_at = now
        # Any ASIN that is some SKU's parent is a parent, even if its own lookup failed.
        parents = {s.parent_asin for s in skus if s.parent_asin}
        for sku in skus:
            if sku.asin in parents:
                sku.is_parent = True
    return len(targets)


def _sync_inventory() -> int:
    total = 0
    failures: list[str] = []
    for marketplace in get_settings().stock_marketplace_list:
        # Each marketplace is saved on its own, so one failing doesn't lose the other.
        try:
            captured_at = datetime.now(UTC)
            parsed = [amazon.parse_summary(s) for s in amazon.iter_inventory_summaries(marketplace)]
            with session_scope() as session:
                skus = _upsert_skus(session, parsed, ("fnsku", "title"), fill_only=("asin",))
                for p in parsed:
                    session.add(
                        InventorySnapshot(
                            sku_id=skus[p["seller_sku"]].id,
                            marketplace=marketplace,
                            captured_at=captured_at,
                            **p["quantities"],
                        )
                    )
            log.info("sync_inventory %s: %s SKUs", marketplace, len(parsed))
            total += len(parsed)
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_inventory %s failed", marketplace)
            failures.append(f"{marketplace}: {type(exc).__name__}: {exc}")

    with session_scope() as session:
        pruned = prune_snapshots(session, datetime.now(UTC))
    if pruned:
        log.info("Pruned %s old snapshots", pruned)

    # New SKUs may have appeared: check whether any are parents.
    refresh_catalog(only_unchecked=True)
    # Our FBA shipments: does Amazon count them as inbound yet? (Never fails the sync.)
    try:
        refresh_amazon_inbound()
    except Exception:
        log.exception("FBA inbound check failed")
    # Amazon's inbound shipments, for the Overview's "Amazon shipments" panel.
    try:
        refresh_amazon_shipments()
    except Exception:
        log.exception("Amazon shipments check failed")

    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def refresh_amazon_inbound() -> int:
    """Ask Amazon (Fulfillment Inbound API) about the Amazon legs of our shipments still on
    the way that have an FBA shipment ID, and the Amazon delivery destinations of DDP orders.

    Once Amazon counts a leg as inbound (shipped or later), its units are in Amazon's Inbound
    figure, so the Stock tab's Transit leaves them out. The leg's FC code is filled in too.
    Errors are logged, never raised: Transit then simply keeps counting the units.
    Returns legs updated.
    """
    updated = 0
    with session_scope() as session:
        legs: list = session.scalars(
            select(ShipmentLeg)
            .join(Shipment, Shipment.id == ShipmentLeg.shipment_id)
            .where(
                ShipmentLeg.status.in_(TRANSIT_STATUSES),
                Shipment.status != "cancelled",
                ShipmentLeg.destination.in_(AMAZON_DESTINATIONS),
                ShipmentLeg.fba_shipment_id.is_not(None),
            )
        ).all()
        legs = list(legs)
        # DDP orders: Amazon delivery destinations not yet received.
        legs += session.scalars(
            select(DdpDestination)
            .join(PurchaseOrder, PurchaseOrder.id == DdpDestination.order_id)
            .where(
                PurchaseOrder.status.in_(("in_production", "ready_for_shipment")),
                DdpDestination.received_at.is_(None),
                DdpDestination.destination.in_(AMAZON_DESTINATIONS),
                DdpDestination.fba_shipment_id.is_not(None),
            )
        ).all()
        by_marketplace: dict[str, list] = {}
        for leg in legs:
            by_marketplace.setdefault(destination_marketplace(leg.destination), []).append(leg)
        for marketplace, items in by_marketplace.items():
            try:
                found = amazon.fetch_inbound_details([leg.fba_shipment_id for leg in items], marketplace)
            except Exception:
                log.exception(
                    "Could not check FBA inbound shipments for %s (does the SP-API app have the "
                    "Amazon Fulfillment role?)", marketplace,
                )
                continue
            checked_at = datetime.now(UTC)
            for leg in items:
                info = found.get(leg.fba_shipment_id)
                if info and info.status:
                    leg.amazon_status = info.status
                    updated += 1
                if info and info.fc_code and not leg.fc_code:
                    leg.fc_code = info.fc_code
                leg.amazon_checked_at = checked_at
    log.info("FBA inbound check: %s legs updated", updated)
    return updated


def merge_listings(per_marketplace: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """One row per seller SKU: active if active in any enabled marketplace; FBA if Amazon
    fulfils it in any enabled marketplace."""
    merged: dict[str, dict[str, Any]] = {}
    for listings in per_marketplace:
        for row in listings:
            current = merged.setdefault(row["seller_sku"], dict(row))
            if row["status"] == "active":
                current["status"] = "active"
            current["asin"] = current["asin"] or row["asin"]
            current["title"] = current["title"] or row["title"]
            channel = row.get("fulfillment_channel")
            if channel == "FBA" or not current.get("fulfillment_channel"):
                current["fulfillment_channel"] = channel
    for row in merged.values():
        row["listing_status"] = row.pop("status")
    return list(merged.values())


def _sync_listings() -> int:
    """Every SALES_MARKETPLACES marketplace's listings (UK and France): each recorded under its
    own marketplace in the catalogue (a France listing links to a master product on its own)."""
    per_marketplace = []
    marketplaces = get_settings().sales_marketplace_list
    for marketplace in marketplaces:
        listings = amazon.parse_listings(amazon.fetch_listings_report(marketplace))
        log.info("sync_listings %s: %s listings", marketplace, len(listings))
        per_marketplace.append(listings)
    rows = merge_listings(per_marketplace)
    with session_scope() as session:
        _upsert_skus(session, rows, ("asin", "title", "listing_status", "fulfillment_channel"))
    refresh_catalog(only_unchecked=False)
    # The existing Amazon transaction is committed first. Catalogue mirroring never
    # alters marketplace listings and cannot roll back or fail the legacy sync.
    try:
        from app.services.catalogue import mirror_amazon
        with session_scope() as session:
            for marketplace, listings in zip(marketplaces, per_marketplace):
                mirror_amazon(session, listings, marketplace)
    except Exception as exc:
        log.warning("Master catalogue mirror skipped (%s)", type(exc).__name__)
    return len(rows)


SALES_SYNC_DAYS = 3  # orders change after the fact (cancellations), so re-read 3 days
# The first sales sync of each day re-reads 29 days instead: an order cancelled later than 3 days
# after it was placed then drops out too, so the totals match Seller Central's Sales dashboard.
# (29, as the range runs to tomorrow and the orders report allows 30 days at most.)
SALES_RECHECK_DAYS = 29
BACKFILL_YEARS = 5  # how far back backfill_sales tries by default
BACKFILL_MAX_YEARS = 5
EMPTY_CHUNKS_TO_STOP = 6  # six 30-day chunks in a row with no orders: history has run out
BACKFILL_CHUNK_DAYS = 30  # the most the orders report allows at once
BACKFILL_PAUSE_SECONDS = 60  # createReport allows about one request a minute


def day_chunks(start: date, end: date, size: int = BACKFILL_CHUNK_DAYS) -> list[tuple[date, date]]:
    """[start, end) split into [from, to) ranges of at most `size` days."""
    chunks = []
    while start < end:
        chunks.append((start, min(start + timedelta(days=size), end)))
        start += timedelta(days=size)
    return chunks


def _store_sales(
    marketplace: str, first_day: date, end_day: date, sales: list[amazon.DailySale]
) -> int:
    """Replace Amazon's daily_sales for [first_day, end_day) with these totals.

    Replacing (not adding) means a cancelled order disappears on the next sync. Only the
    Amazon channel is touched; other channels' rows are left alone. Returns rows written.
    """
    with session_scope() as session:
        skus = _upsert_skus(
            session, [{"seller_sku": s.seller_sku, "asin": s.asin} for s in sales], (), fill_only=("asin",)
        )
        previous_identities={(row.sku_id,row.date):row.master_variant_id for row in session.scalars(select(DailySales).where(DailySales.channel=='amazon',DailySales.marketplace==marketplace,DailySales.date>=first_day,DailySales.date<end_day))}
        session.execute(
            delete(DailySales).where(
                DailySales.channel == "amazon",
                DailySales.marketplace == marketplace,
                DailySales.date >= first_day,
                DailySales.date < end_day,
            )
        )
        rows = 0
        for s in sales:
            if first_day <= s.day < end_day:
                session.add(
                    DailySales(
                        sku_id=skus[s.seller_sku].id,
                        master_variant_id=previous_identities.get((skus[s.seller_sku].id,s.day),skus[s.seller_sku].master_variant_id),
                        channel="amazon",
                        marketplace=marketplace,
                        date=s.day,
                        units=s.units,
                        orders=s.orders,
                        revenue=s.revenue,
                        currency=s.currency or amazon.CURRENCIES[marketplace],
                    )
                )
                rows += 1
    # Customer-only SKUs can be reviewed even before a listings/inventory report arrives.
    # This local observation follows the committed sales import and cannot undo it.
    try:
        from app.services import catalogue
        from app.models import MarketplaceListing
        with session_scope() as session:
            for sale in {s.seller_sku:s for s in sales if first_day<=s.day<end_day}.values():
                existing=session.scalar(select(MarketplaceListing.id).where(MarketplaceListing.provider=='amazon',MarketplaceListing.region==marketplace,
                    MarketplaceListing.seller_account==catalogue.AMAZON_ACCOUNT,MarketplaceListing.listing_key==sale.seller_sku))
                if existing:continue
                sku=session.scalar(select(Sku).where(Sku.seller_sku==sale.seller_sku))
                if sku is None or sku.is_parent or sku.catalogue_only:continue
                listing=catalogue.upsert_listing(session,dict(provider='amazon',region=marketplace,seller_account=catalogue.AMAZON_ACCOUNT,
                    marketplace_sku=sale.seller_sku,listing_identifier=sale.asin,title=(sku.title or '')[:500]),observed=True)
                listing.source_sku_id=sku.id
    except Exception as exc:
        log.warning('Customer SKU catalogue observation skipped (%s)',type(exc).__name__)
    return rows


def _sync_sales_range(marketplace: str, first_day: date, end_day: date) -> int:
    """Fetch the orders report for local days [first_day, end_day) and store it."""
    zone = ZoneInfo(get_settings().timezone)
    start = datetime.combine(first_day, datetime.min.time(), tzinfo=zone)
    # Amazon rejects an end time in the future.
    end = min(
        datetime.combine(end_day, datetime.min.time(), tzinfo=zone),
        datetime.now(UTC) - timedelta(minutes=5),
    )
    text_ = amazon.fetch_report(
        marketplace, amazon.ORDERS_REPORT, start=start, end=end, empty_if_cancelled=True
    )
    sales = amazon.parse_orders(text_, marketplace, get_settings().timezone)
    rows = _store_sales(marketplace, first_day, end_day, sales)
    store_order_markets(amazon.order_marketplaces(text_, get_settings().timezone))
    log.info("Sales %s %s to %s: %s rows", marketplace, first_day, end_day - timedelta(days=1), rows)
    return rows


def _local_today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def _local_start(day: date) -> datetime:
    """The start of a local day, for a report request."""
    return datetime.combine(day, datetime.min.time(), tzinfo=ZoneInfo(get_settings().timezone))


def _local_end(day: date) -> datetime:
    """The start of a local day as a report's end; Amazon rejects an end in the future."""
    return min(_local_start(day), datetime.now(UTC) - timedelta(minutes=5))


def _synced_sales_today(today: date) -> bool:
    """Whether a sales sync has already succeeded since the start of the local day."""
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(SyncRun).where(
            SyncRun.job == "sync_sales", SyncRun.status == "success", SyncRun.started_at >= _local_start(today).astimezone(UTC))) > 0


def _sync_sales() -> int:
    today = _local_today()
    days = SALES_SYNC_DAYS if _synced_sales_today(today) else SALES_RECHECK_DAYS
    first_day = today - timedelta(days=days)
    # Each marketplace on its own (UK and France): one failing doesn't lose the other.
    total, failures = 0, []
    for m in get_settings().sales_marketplace_list:
        try:
            total += _sync_sales_range(m, first_day, today + timedelta(days=1))
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_sales %s failed", m)
            failures.append(f"{m}: {type(exc).__name__}: {exc}")
    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def _amazon_refuses_dates(exc: Exception) -> bool:
    """Amazon's "that start date is too far back" answer: a 400 error, or a report that
    ends FATAL. (Backfill can be run again, so stopping early is never harmful.)"""
    text = str(exc).lower()
    return (
        isinstance(exc, SellingApiBadRequestException)
        or "datastarttime" in text
        or "status fatal" in text
    )


def sales_history_start() -> date | None:
    with session_scope() as session:
        return session.scalar(select(func.min(DailySales.date)))


def _backfill_sales(
    years: int = BACKFILL_YEARS, sleep: Callable[[float], None] = time.sleep
) -> int:
    """Load sales history going back up to `years` years, newest month first.

    It stops early when Amazon refuses older dates, or after EMPTY_CHUNKS_TO_STOP months
    in a row with no orders at all (the history has run out). Safe to run again: each
    chunk replaces its days.
    """
    years = max(1, min(int(years), BACKFILL_MAX_YEARS))
    today = _local_today()
    chunks = day_chunks(today - timedelta(days=365 * years), today + timedelta(days=1))[::-1]
    rows = 0
    for marketplace in get_settings().sales_marketplace_list:
        empty_run = 0
        for i, (first_day, end_day) in enumerate(chunks):
            if i:
                sleep(BACKFILL_PAUSE_SECONDS)
            log.info(
                "backfill_sales %s: chunk %s of %s (%s to %s)",
                marketplace, i + 1, len(chunks), first_day, end_day - timedelta(days=1),
            )
            try:
                written = _sync_sales_range(marketplace, first_day, end_day)
            except Exception as exc:
                if _amazon_refuses_dates(exc):
                    log.info("Amazon has no order data before %s: stopping here", end_day)
                    break
                raise
            rows += written
            empty_run = 0 if written else empty_run + 1
            if empty_run >= EMPTY_CHUNKS_TO_STOP:
                log.info("No orders for %s months before %s: stopping here", EMPTY_CHUNKS_TO_STOP, end_day)
                break
    start = sales_history_start()
    log.info("Sales history now starts on %s", start or "(no sales found)")
    print(f"Sales history now starts on {start or '(no sales found)'}")
    return rows


# ---------------------------------------------------------------- returns

RETURNS_SYNC_DAYS = 45  # returns keep arriving and changing status for weeks: re-read 45 days
RETURNS_BACKFILL_MONTHS = 12


def store_order_markets(found: list[tuple[str, str, date | None]]) -> int:
    """Remember which marketplace each order was placed on (a one-way key of its number), so
    returns can be put under it. Returns how many were new or changed."""
    keyed = {returns.order_key(order_id): (market, day) for order_id, market, day in found if order_id}
    changed = 0
    with session_scope() as session:
        keys = list(keyed)
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            existing = {row.order_key: row for row in session.scalars(select(AmazonOrderMarket).where(AmazonOrderMarket.order_key.in_(chunk)))}
            for key in chunk:
                market, day = keyed[key]
                row = existing.get(key)
                if row is None:
                    session.add(AmazonOrderMarket(order_key=key, marketplace=market, order_date=day))
                    changed += 1
                elif row.marketplace != market:
                    row.marketplace = market
                    changed += 1
    return changed


def _store_returns(channel: str, first_day: date, end_day: date, attributed: list[tuple[str, returns.ReturnRow, str]],
                   marketplaces: tuple[str, ...]) -> dict[str, int]:
    """Replace this channel's returns for [first_day, end_day), in every returns marketplace,
    with these (each under its own marketplace). Returns rows written per marketplace."""
    with session_scope() as session:
        matched = returns.match_skus(session, [r for _, r, _ in attributed])
        session.execute(delete(AmazonReturn).where(
            AmazonReturn.marketplace.in_(marketplaces), AmazonReturn.channel == channel,
            AmazonReturn.return_date >= first_day, AmazonReturn.return_date < end_day,
        ))
        written: dict[str, int] = {}
        for market, r, how in attributed:
            if first_day <= r.return_date < end_day:
                session.add(AmazonReturn(
                    marketplace=market, channel=channel, return_date=r.return_date,
                    sku_id=matched.get(r.seller_sku), seller_sku=r.seller_sku, asin=r.asin, quantity=r.quantity,
                    reason=r.reason, disposition=r.disposition, status=r.status, comment=r.comment,
                    order_key=r.order_key, attributed_by=how, synced_at=datetime.now(UTC),
                    order_id=r.order_id, fulfillment_center=r.fulfillment_center, license_plate=r.license_plate,
                ))
                written[market] = written.get(market, 0) + 1
    return written


def _sync_returns_range(first_day: date, end_day: date) -> dict[str, int]:
    """Both returns reports (FBA, FBM) for local days [first_day, end_day), read for every
    RETURNS_MARKETPLACES marketplace, each return stored once under its own order's marketplace
    (returns.attribute). A channel is only replaced when every marketplace's report was read.
    Returns rows written per marketplace."""
    tz = get_settings().timezone
    zone = ZoneInfo(tz)
    marketplaces = get_settings().returns_marketplace_list
    start = datetime.combine(first_day, datetime.min.time(), tzinfo=zone)
    end = min(datetime.combine(end_day, datetime.min.time(), tzinfo=zone), datetime.now(UTC) - timedelta(minutes=5))
    written: dict[str, int] = {}
    problems = []
    for channel, report in returns.REPORTS.items():
        by_request: dict[str, list[returns.ReturnRow]] = {}
        failed = False
        for marketplace in marketplaces:
            try:
                text_ = amazon.fetch_report(marketplace, report, start=start, end=end, empty_if_cancelled=True)
            except Exception as exc:
                if channel == "fbm" and "FATAL" in str(exc):
                    # Sellers without FBM listings often get no FBM returns report at all.
                    log.warning("No FBM returns report for %s (%s): skipped", marketplace, exc)
                    by_request[marketplace] = []
                    continue
                problems.append(f"{marketplace} {channel.upper()}: {exc}")
                failed = True
                continue
            by_request[marketplace] = returns.PARSERS[channel](text_, tz)
        if failed:
            continue  # keep what's stored rather than half-replace it
        keys = {r.order_key for rows in by_request.values() for r in rows if r.order_key}
        with session_scope() as session:
            order_markets = {row.order_key: row.marketplace for row in session.scalars(
                select(AmazonOrderMarket).where(AmazonOrderMarket.order_key.in_(keys or {""})))}
            sku_markets = returns.sku_marketplaces(session, marketplaces, _local_today())
        attributed = returns.attribute(by_request, order_markets, marketplaces[0], sku_markets)
        for market, n in _store_returns(channel, first_day, end_day, attributed, marketplaces).items():
            written[market] = written.get(market, 0) + n
        log.info("Returns %s %s to %s: %s", channel.upper(), first_day, end_day - timedelta(days=1),
                 ", ".join(f"{m} {n}" for m, n in sorted(written.items())) or "none")
    if problems:
        raise RuntimeError("; ".join(problems))
    return written


def _sync_returns() -> int:
    """The last RETURNS_SYNC_DAYS days, for every RETURNS_MARKETPLACES marketplace."""
    today = _local_today()
    return sum(_sync_returns_range(today - timedelta(days=RETURNS_SYNC_DAYS), today + timedelta(days=1)).values())


def _backfill_returns(months: int = RETURNS_BACKFILL_MONTHS, sleep: Callable[[float], None] = time.sleep) -> int:
    """Load returns going back `months` months (default 12), newest month first, 30 days at
    a time. Safe to run again: each chunk replaces its days."""
    months = max(1, min(int(months), 24))
    today = _local_today()
    chunks = day_chunks(today - timedelta(days=round(months * 30.5)), today + timedelta(days=1))[::-1]
    written, problems = 0, []
    for i, (first_day, end_day) in enumerate(chunks):
        if i:
            sleep(BACKFILL_PAUSE_SECONDS)
        log.info("backfill_returns: chunk %s of %s (%s to %s)", i + 1, len(chunks), first_day, end_day - timedelta(days=1))
        try:
            written += sum(_sync_returns_range(first_day, end_day).values())
        except Exception as exc:
            problems.append(str(exc))
    print(f"Returns loaded: {written} rows")
    if problems:
        raise RuntimeError("; ".join(problems))
    return written


def sync_returns() -> bool:
    return _run_job("sync_returns", _sync_returns)


def backfill_returns(months: int = RETURNS_BACKFILL_MONTHS) -> bool:
    return _run_job("backfill_returns", lambda: _backfill_returns(months))


def _sync_inventory_health() -> int:
    """Amazon's Manage Inventory Health and stranded inventory reports, for each stock marketplace
    (Reports → Amazon → Inventory Health). Each marketplace is saved on its own."""
    total, failures = 0, []
    for marketplace in get_settings().stock_marketplace_list:
        try:
            planning = inventory_health.parse_planning(
                amazon.fetch_report(marketplace, inventory_health.PLANNING_REPORT), marketplace)
            stranded = inventory_health.parse_stranded(
                amazon.fetch_report(marketplace, inventory_health.STRANDED_REPORT, empty_if_cancelled=True))
            with session_scope() as session:
                total += inventory_health.store(session, marketplace, planning, stranded, _local_today(), datetime.now(UTC))
            log.info("sync_inventory_health %s: %s SKUs, %s stranded", marketplace, len(planning), len(stranded))
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_inventory_health %s failed", marketplace)
            failures.append(f"{marketplace}: {type(exc).__name__}: {exc}")
    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def _sync_search_brand() -> int:
    """Brand Analytics' Search Query Performance and Search Catalog Performance reports, a week at a
    time, for each stock marketplace (Reports → Amazon → Search & Brand): at most
    search_brand.WEEKS_PER_RUN missing weeks per account, newest first."""
    total, failures = 0, []
    today = _local_today()
    for marketplace in get_settings().stock_marketplace_list:
        try:
            with session_scope() as session:
                asins = search_brand.brand_asins(session, marketplace, today)
                weeks = search_brand.weeks_to_load(session, marketplace, today)
            for start, reports in weeks:
                end = start + timedelta(days=6)
                if "catalog" in reports:
                    text = amazon.fetch_report(marketplace, search_brand.CATALOG_REPORT, start, end, empty_if_cancelled=True,
                                               options={"reportPeriod": "WEEK"})
                    with session_scope() as session:
                        total += search_brand.store_week(session, marketplace, "catalog", start, search_brand.parse_catalog(text),
                                                         datetime.now(UTC), today)
                if "queries" in reports and asins:
                    rows = []
                    for batch in search_brand.asin_batches(asins):
                        text = amazon.fetch_report(marketplace, search_brand.QUERIES_REPORT, start, end, empty_if_cancelled=True,
                                                   options={"reportPeriod": "WEEK", "asin": batch})
                        rows += search_brand.parse_queries(text)
                    with session_scope() as session:
                        total += search_brand.store_week(session, marketplace, "queries", start, rows, datetime.now(UTC), today)
                log.info("sync_search_brand %s: week of %s read", marketplace, start)
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_search_brand %s failed", marketplace)
            failures.append(f"{marketplace}: {search_brand.refused_message(exc) or f'{type(exc).__name__}: {exc}'}")
    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def sync_search_brand() -> bool:
    return _run_job("sync_search_brand", _sync_search_brand)


def _sync_rankings() -> int:
    """Each product's Best Sellers Rank (Catalog Items API, salesRanks), for UK and France
    (Reports → Amazon → Ranking). Each marketplace is saved on its own; a second run the same day
    replaces that day's."""
    total, failures = 0, []
    today = _local_today()
    for marketplace in get_settings().sales_marketplace_list:
        try:
            with session_scope() as session:
                asins = ranking.asins_to_rank(session, marketplace, today)
            if not asins:
                continue
            items = amazon.fetch_catalog_items(asins, marketplace, included="salesRanks")
            rows = ranking.parse_ranks(items, amazon.MARKETPLACES[marketplace].marketplace_id)
            with session_scope() as session:
                total += ranking.store(session, marketplace, rows, today, datetime.now(UTC))
            log.info("sync_rankings %s: %s ASINs, %s ranks", marketplace, len(asins), len(rows))
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_rankings %s failed", marketplace)
            failures.append(f"{marketplace}: {type(exc).__name__}: {exc}")
    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def sync_rankings() -> bool:
    return _run_job("sync_rankings", _sync_rankings)


def _sync_sales_traffic() -> int:
    """Amazon's Sales and Traffic report for UK and France (Reports → Amazon → Sales & Traffic): the
    day totals for the last TOTAL_DAYS days in one report, then by child ASIN one day a report: the
    last few days again and some older missing ones (sales_traffic.asin_days_to_load).

    Amazon allows only a few reports in a burst, then about one a minute (shared with the other
    syncs): when it says the quota is used up, the run keeps what it saved and stops; the next
    run carries on from there. Only a run that saved nothing at all fails."""
    from sp_api.base.exceptions import SellingApiRequestThrottledException
    total, failures, quota = 0, [], False
    yesterday = _local_today() - timedelta(days=1)
    options = {"dateGranularity": "DAY", "asinGranularity": "CHILD"}
    for marketplace in get_settings().sales_marketplace_list:
        if quota:
            break
        try:
            text_ = amazon.fetch_report(marketplace, sales_traffic.REPORT, yesterday - timedelta(days=sales_traffic.TOTAL_DAYS - 1),
                                        yesterday, empty_if_cancelled=True, options=options)
            days, _ = sales_traffic.parse(text_)
            with session_scope() as session:
                total += sales_traffic.store_days(session, marketplace, days, datetime.now(UTC))
                wanted = sales_traffic.asin_days_to_load(session, marketplace, yesterday)
            loaded = 0
            for day in wanted:
                text_ = amazon.fetch_report(marketplace, sales_traffic.REPORT, day, day, empty_if_cancelled=True, options=options)
                _, asins = sales_traffic.parse(text_)
                with session_scope() as session:
                    total += sales_traffic.store_asins(session, marketplace, day, asins, datetime.now(UTC))
                loaded += 1
            log.info("sync_sales_traffic %s: %s days, %s days by ASIN", marketplace, len(days), loaded)
        except amazon.AmazonConfigError:
            raise
        except SellingApiRequestThrottledException:
            log.warning("sync_sales_traffic %s: Amazon's report quota is used up for now; the next run carries on", marketplace)
            quota = True
        except Exception as exc:
            log.exception("sync_sales_traffic %s failed", marketplace)
            failures.append(f"{marketplace}: {type(exc).__name__}: {exc}")
    if failures or (quota and not total):
        raise RuntimeError(f"{total} rows saved, but: " + (" | ".join(failures) or
                           "Amazon's report quota is used up for now (about one report a minute); try again in a while."))
    return total


def sync_sales_traffic() -> bool:
    return _run_job("sync_sales_traffic", _sync_sales_traffic)


def _sync_listing_health() -> int:
    """Each listing's state from the Listings Items API, for UK and France (Reports → Amazon →
    Listing Health). Needs the seller ID: AMAZON_SELLER_ID, else the Amazon Ads connection's."""
    from app.services import amazon_ads
    total, failures = 0, []
    today = _local_today()
    for marketplace in get_settings().sales_marketplace_list:
        try:
            with session_scope() as session:
                skus = listing_health.skus_to_check(session, marketplace, today)
                seller = amazon_ads.seller_id(session, marketplace) if skus else None
            if not skus:
                continue
            if not seller:
                raise RuntimeError("No Amazon seller ID: connect Amazon Ads (Connected accounts) or set AMAZON_SELLER_ID on the server.")
            items = amazon.fetch_listing_items(seller, skus, marketplace)
            mp_id = amazon.MARKETPLACES[marketplace].marketplace_id
            rows = [listing_health.parse_item(sku, payload, mp_id) for sku, payload in items.items()]
            with session_scope() as session:
                total += listing_health.store(session, marketplace, rows, today, datetime.now(UTC))
            log.info("sync_listing_health %s: %s listings", marketplace, len(rows))
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_listing_health %s failed", marketplace)
            failures.append(f"{marketplace}: {type(exc).__name__}: {exc}")
    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def sync_listing_health() -> bool:
    return _run_job("sync_listing_health", _sync_listing_health)


def sync_inventory_health() -> bool:
    return _run_job("sync_inventory_health", _sync_inventory_health)


def _sync_lost_damaged() -> int:
    """Amazon's inventory ledger adjustments and reimbursements, for each stock marketplace (Reports →
    Amazon → Lost & Damaged): 18 months the first time, then the last 60 days. Each marketplace is
    saved on its own."""
    total, failures = 0, []
    for marketplace in get_settings().stock_marketplace_list:
        try:
            with session_scope() as session:
                first, last = lost_damaged.window(session, marketplace, _local_today())
            start = datetime.combine(first, datetime.min.time(), UTC)
            end = min(datetime.combine(last, datetime.max.time(), UTC), datetime.now(UTC) - timedelta(minutes=5))
            ledger = lost_damaged.parse_ledger(
                amazon.fetch_report(marketplace, lost_damaged.LEDGER_REPORT, start, end, empty_if_cancelled=True), marketplace)
            paid = lost_damaged.parse_reimbursements(
                amazon.fetch_report(marketplace, lost_damaged.REIMBURSEMENTS_REPORT, start, end, empty_if_cancelled=True),
                marketplace)
            with session_scope() as session:
                total += lost_damaged.store(session, marketplace, first, last, ledger, paid)
            log.info("sync_lost_damaged %s: %s adjustments, %s reimbursements", marketplace, len(ledger), len(paid))
        except amazon.AmazonConfigError:
            raise
        except Exception as exc:
            log.exception("sync_lost_damaged %s failed", marketplace)
            failures.append(f"{marketplace}: {type(exc).__name__}: {exc}")
    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def sync_lost_damaged() -> bool:
    return _run_job("sync_lost_damaged", _sync_lost_damaged)


def sync_inventory() -> bool:
    return _run_job("sync_inventory", _sync_inventory)


def sync_listings() -> bool:
    return _run_job("sync_listings", _sync_listings)


def sync_sales() -> bool:
    return _run_job("sync_sales", _sync_sales)


def refresh_amazon_shipments() -> int:
    """Fetch Amazon's open FBA inbound shipments for each enabled marketplace and cache them
    (services/amazon_inbound.py). A marketplace that fails keeps its last cached list.
    Returns shipments cached."""
    total, fetched = 0, {}
    for marketplace in get_settings().marketplaces:
        try:
            fetched[marketplace] = amazon_inbound.fetch_shipments(marketplace)
        except Exception:
            log.exception("Could not fetch Amazon inbound shipments for %s (does the SP-API app have the "
                          "Amazon Fulfillment role?)", marketplace)
    # A plan filed under one marketplace can ship to the other's: each shipment is cached under its own.
    for marketplace in fetched:
        shipments = [s for found in fetched.values() for s in found if s.marketplace == marketplace]
        with session_scope() as session:
            total += amazon_inbound.store(session, marketplace, shipments)
    log.info("Amazon shipments: %s cached", total)
    return total


def _sync_amazon_shipments() -> int:
    """Shipments → Amazon shipments: every FBA inbound shipment of UK and FR (the sales
    marketplaces), from the Fulfillment Inbound API (services/amazon_fba_shipments.py). A
    marketplace that fails keeps what's stored; the job fails only if every one did."""
    from app.services import amazon_fba_shipments

    total, problems = 0, []
    marketplaces = get_settings().sales_marketplace_list
    for marketplace in marketplaces:
        try:
            with session_scope() as session:
                known = amazon_fba_shipments.known(session, marketplace)
            shipments = amazon_fba_shipments.fetch(marketplace, known)
            with session_scope() as session:
                total += amazon_fba_shipments.store(session, shipments)
        except Exception as exc:
            log.exception("Could not sync the Amazon shipments of %s", marketplace)
            problems.append(f"{marketplace}: {exc}")
    log.info("Amazon shipments: %s synced", total)
    if problems and len(problems) == len(marketplaces):
        raise RuntimeError("; ".join(problems))
    return total


def sync_amazon_shipments() -> bool:
    return _run_job("sync_amazon_shipments", _sync_amazon_shipments)


def sync_fba_shipments() -> bool:
    return _run_job("sync_fba_shipments", refresh_amazon_shipments)


def sync_inbound() -> bool:
    return _run_job("sync_inbound", refresh_amazon_inbound)


def _support_purge() -> int:
    """Support's buyer data older than 90 days (app/support/privacy.py), and the daily counts of
    eBay's account deletion notifications after a year. Every environment: dev copies production."""
    from app.support import privacy
    from app.support.models import DeletionDay

    with session_scope() as session:
        removed = privacy.purge(session)
        old_days = session.execute(delete(DeletionDay).where(
            DeletionDay.day < datetime.now(UTC).date() - timedelta(days=365))).rowcount or 0
    log.info("Support: %s rows of buyer data older than %s days removed, %s old deletion counts",
             removed, privacy.RETENTION_DAYS, old_days)
    return removed


def support_purge() -> bool:
    return _run_job("support_purge", _support_purge)


def _support_ebay() -> int:
    """Support → eBay at Level 0: open eBay cases into the queue, their tracking, and a suggestion
    for each new or changed one (within the monthly budget). Nothing is sent to anyone."""
    from app.support.ebay import cases

    with session_scope() as session:
        result = cases.check(session, _local_today())
    log.info("Support eBay: %s", {k: v for k, v in result.items() if k != "reason"})
    if result.get("reason"):
        log.info("Support eBay: suggestions waiting: %s", result["reason"])
    return result.get("suggested", 0)


def support_ebay() -> bool:
    return _run_job("support_ebay", _support_ebay)


def _support_claims_mail() -> int:
    """Support → Carrier claims: the carriers' new emails (read-only), each claim moved on from what
    they say. Paid or rejected is only suggested, for a person to confirm."""
    from app.support import claim_mail

    with session_scope() as session:
        result = claim_mail.check(session, _local_today())
    log.info("Support claims mail: %s", {k: v for k, v in result.items() if k != "reason"})
    if result.get("reason"):
        log.info("Support claims mail: %s", result["reason"])
    return result.get("updated", 0)


def support_claims_mail() -> bool:
    return _run_job("support_claims_mail", _support_claims_mail)


def _shipment_notifications() -> int:
    """The bell's shipment reminders (services/notifications.py): not arrived 30 days after
    dispatch; freight paid but the order still Ready for shipment. In-app only, every environment."""
    from app.services import notifications

    with session_scope() as session:
        return notifications.send_due(session, _local_today())


def shipment_notifications() -> bool:
    return _run_job("shipment_notifications", _shipment_notifications)


def _sync_amazon_ads() -> int:
    """Amazon Ads reports (SP by SKU, SB and SD by campaign) for the chosen UK and FR profiles:
    the last 14 days (90 the first time, 21 on dev), asked for and collected when Amazon has made
    them (collect_amazon_ads). Nothing to do while Amazon Ads isn't connected."""
    from app.services import amazon_ads

    with session_scope() as session:
        if not amazon_ads.connected(session):
            return 0
        result = amazon_ads.sync(session, _local_today())
        if result.problems and not result.rows:
            raise RuntimeError("; ".join(result.problems))
        return result.rows


def sync_amazon_ads() -> bool:
    return _run_job("sync_amazon_ads", _sync_amazon_ads)


def _collect_amazon_ads() -> int:
    from app.services import amazon_ads

    with session_scope() as session:
        result = amazon_ads.sync(session, _local_today(), asking=False, wait_rounds=0)
        if result.problems and not result.rows:
            raise RuntimeError("; ".join(result.problems))
        return result.rows


def collect_amazon_ads() -> bool:
    """The Amazon Ads reports Amazon has finished since they were asked for (it can take hours).
    Every environment, every 15 minutes; it only calls Amazon (and is only recorded) when some
    are waiting."""
    from app.services import amazon_ads

    with session_scope() as session:
        if not amazon_ads.connected(session) or not amazon_ads.pending_reports(session):
            return True
    return _run_job("collect_amazon_ads", _collect_amazon_ads)


def backfill_sales(years: int = BACKFILL_YEARS) -> bool:
    return _run_job("backfill_sales", lambda: _backfill_sales(years))


JOBS: dict[str, Callable[[], bool]] = {
    "sync_inventory": sync_inventory,
    "support_ebay": support_ebay,  # Support's eBay queue; scheduled on production with SUPPORT_EBAY_SCHEDULED
    "support_claims_mail": support_claims_mail,  # the carriers' claim emails; production with SUPPORT_CLAIMS_MAIL_SCHEDULED
    "sync_listings": sync_listings,
    "sync_sales": sync_sales,
    "backfill_sales": backfill_sales,  # by hand: up to 5 years, about 1-2 hours
    "sync_inbound": sync_inbound,  # also runs after every sync_inventory
    "sync_fba_shipments": sync_fba_shipments,  # also runs after every sync_inventory
    "sync_amazon_shipments": sync_amazon_shipments,  # twice a day and at start-up: Shipments → Amazon shipments
    "sync_returns": sync_returns,  # daily: the last 45 days of returns (UK and FR)
    "sync_inventory_health": sync_inventory_health,  # daily 06:10: Reports → Amazon → Inventory Health
    "sync_lost_damaged": sync_lost_damaged,  # daily 06:40: Reports → Amazon → Lost & Damaged
    "sync_search_brand": sync_search_brand,  # daily 05:30: Reports → Amazon → Search & Brand (a few weeks a run)
    "sync_rankings": sync_rankings,  # daily 06:50: Reports → Amazon → Ranking (Best Sellers Rank)
    "sync_sales_traffic": sync_sales_traffic,  # daily 05:50: Reports → Amazon → Sales & Traffic
    "sync_listing_health": sync_listing_health,  # daily 06:20: Reports → Amazon → Listing Health
    "backfill_returns": backfill_returns,  # by hand: the last 12 months of returns (about an hour)
    "shipment_notifications": shipment_notifications,  # daily and at start-up, every environment: the bell's shipment reminders
    "support_purge": support_purge,  # daily and at start-up, every environment: Support's buyer data kept 90 days at most
    "sync_amazon_ads": sync_amazon_ads,
    "collect_amazon_ads": collect_amazon_ads,  # every 15 minutes: Amazon Ads reports Amazon has finished  # daily at 09:20 once Amazon Ads is connected: Advertising, and ad spend per SKU
}


def _finance_jobs() -> dict[str, Callable[[], bool]]:
    from worker import finance_jobs  # imports this module's _run_job

    return {
        "sync_finances": finance_jobs.sync_finances,  # daily: the last 7 days of Amazon money data
        "backfill_finances": finance_jobs.backfill_finances,  # by hand, once: up to 24 months (an hour or two)
        "sync_settlements": finance_jobs.sync_settlements,  # daily: settlement reports (last 90 days)
        "sync_fee_estimates": finance_jobs.sync_fee_estimates,  # daily: fee estimates for recent orders
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = sys.argv[1:]
    JOBS.update(_finance_jobs())
    takes_number = ("backfill_sales", "backfill_returns", "backfill_finances")
    if not args or args[0] not in JOBS or (len(args) > 1 and args[0] not in takes_number) or len(args) > 2:
        sys.exit(f"Usage: python -m worker.jobs [{'|'.join(JOBS)}]   (backfill_sales takes an optional number of "
                 "years, 1-5; backfill_returns an optional number of months, default 12; backfill_finances months, default 24)")
    if args[0] == "backfill_sales" and len(args) == 2:
        sys.exit(0 if backfill_sales(int(args[1])) else 1)
    if args[0] == "backfill_returns" and len(args) == 2:
        sys.exit(0 if backfill_returns(int(args[1])) else 1)
    if args[0] == "backfill_finances" and len(args) == 2:
        sys.exit(0 if JOBS["backfill_finances"](int(args[1])) else 1)
    sys.exit(0 if JOBS[args[0]]() else 1)
