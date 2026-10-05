"""Background jobs. Run one by hand with: python -m worker.jobs sync_inventory"""
import logging
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import DailySales, InventorySnapshot, Sku, SyncRun
from app.services import amazon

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
    for marketplace in get_settings().marketplaces:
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

    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def merge_listings(per_marketplace: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """One row per seller SKU: active if active in any enabled marketplace."""
    merged: dict[str, dict[str, Any]] = {}
    for listings in per_marketplace:
        for row in listings:
            current = merged.setdefault(row["seller_sku"], dict(row))
            if row["status"] == "active":
                current["status"] = "active"
            current["asin"] = current["asin"] or row["asin"]
            current["title"] = current["title"] or row["title"]
    for row in merged.values():
        row["listing_status"] = row.pop("status")
    return list(merged.values())


def _sync_listings() -> int:
    per_marketplace = []
    for marketplace in get_settings().marketplaces:
        listings = amazon.parse_listings(amazon.fetch_listings_report(marketplace))
        log.info("sync_listings %s: %s listings", marketplace, len(listings))
        per_marketplace.append(listings)
    rows = merge_listings(per_marketplace)
    with session_scope() as session:
        _upsert_skus(session, rows, ("asin", "title", "listing_status"))
    refresh_catalog(only_unchecked=False)
    return len(rows)


SALES_SYNC_DAYS = 3  # orders change after the fact (cancellations), so re-read 3 days
BACKFILL_DAYS = 365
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
    log.info("Sales %s %s to %s: %s rows", marketplace, first_day, end_day - timedelta(days=1), rows)
    return rows


def _local_today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def _sync_sales() -> int:
    today = _local_today()
    first_day = today - timedelta(days=SALES_SYNC_DAYS)
    return sum(
        _sync_sales_range(m, first_day, today + timedelta(days=1))
        for m in get_settings().marketplaces
    )


def _backfill_sales(sleep: Callable[[float], None] = time.sleep) -> int:
    today = _local_today()
    chunks = day_chunks(today - timedelta(days=BACKFILL_DAYS), today + timedelta(days=1))
    rows = 0
    for marketplace in get_settings().marketplaces:
        for i, (first_day, end_day) in enumerate(chunks):
            if i:
                sleep(BACKFILL_PAUSE_SECONDS)
            log.info("backfill_sales %s: chunk %s of %s", marketplace, i + 1, len(chunks))
            rows += _sync_sales_range(marketplace, first_day, end_day)
    return rows


def sync_inventory() -> bool:
    return _run_job("sync_inventory", _sync_inventory)


def sync_listings() -> bool:
    return _run_job("sync_listings", _sync_listings)


def sync_sales() -> bool:
    return _run_job("sync_sales", _sync_sales)


def backfill_sales() -> bool:
    return _run_job("backfill_sales", _backfill_sales)


JOBS: dict[str, Callable[[], bool]] = {
    "sync_inventory": sync_inventory,
    "sync_listings": sync_listings,
    "sync_sales": sync_sales,
    "backfill_sales": backfill_sales,  # run once by hand; takes about 30-60 minutes
}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(sys.argv) != 2 or sys.argv[1] not in JOBS:
        sys.exit(f"Usage: python -m worker.jobs [{'|'.join(JOBS)}]")
    sys.exit(0 if JOBS[sys.argv[1]]() else 1)
