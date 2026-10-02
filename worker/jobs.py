"""Background jobs. Run one by hand with: python -m worker.jobs sync_inventory"""
import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import InventorySnapshot, Sku, SyncRun
from app.services import amazon
from app.services.products import assign_products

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
    session: Session, rows: list[dict[str, Any]], fields: tuple[str, ...]
) -> dict[str, Sku]:
    """Make sure every seller SKU exists, updating `fields` from Amazon when present."""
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
    """Look up parent ASINs in the catalog, flag parents, and link SKUs to products.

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
        # Parents we haven't seen yet: fetch them too, for their titles.
        missing = sorted({i.parent_asin for i in infos.values() if i.parent_asin} - infos.keys())
        for item in amazon.fetch_catalog_items(missing, marketplace):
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
                sku.catalog_checked_at = now
        # Any ASIN that is some SKU's parent is a parent, even if its own lookup failed.
        parents = {s.parent_asin for s in skus if s.parent_asin}
        for sku in skus:
            if sku.asin in parents:
                sku.is_parent = True
        created = assign_products(session, {a: i.title for a, i in infos.items()})
    if created:
        log.info("Created %s new products", created)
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
                skus = _upsert_skus(session, parsed, ("asin", "fnsku", "title"))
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

    # New SKUs may have appeared: find their parents and products.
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


def sync_inventory() -> bool:
    return _run_job("sync_inventory", _sync_inventory)


def sync_listings() -> bool:
    return _run_job("sync_listings", _sync_listings)


JOBS: dict[str, Callable[[], bool]] = {
    "sync_inventory": sync_inventory,
    "sync_listings": sync_listings,
}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(sys.argv) != 2 or sys.argv[1] not in JOBS:
        sys.exit(f"Usage: python -m worker.jobs [{'|'.join(JOBS)}]")
    sys.exit(0 if JOBS[sys.argv[1]]() else 1)
