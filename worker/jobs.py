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


def _upsert_skus(session: Session, parsed: list[dict[str, Any]]) -> dict[str, Sku]:
    """Make sure every seller SKU exists. New ones have no product until assigned."""
    codes = {p["seller_sku"] for p in parsed}
    existing = {
        s.seller_sku: s
        for s in session.scalars(select(Sku).where(Sku.seller_sku.in_(codes)))
    }
    for p in parsed:
        sku = existing.get(p["seller_sku"])
        if sku is None:
            sku = Sku(seller_sku=p["seller_sku"])
            session.add(sku)
            existing[sku.seller_sku] = sku
        for field in ("asin", "fnsku", "title"):
            if p[field]:
                setattr(sku, field, p[field])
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


def _sync_inventory() -> int:
    total = 0
    failures: list[str] = []
    for marketplace in amazon.MARKETPLACES:
        # Each marketplace is saved on its own, so one failing doesn't lose the other.
        try:
            captured_at = datetime.now(UTC)
            parsed = [amazon.parse_summary(s) for s in amazon.iter_inventory_summaries(marketplace)]
            with session_scope() as session:
                skus = _upsert_skus(session, parsed)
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

    if failures:
        raise RuntimeError(f"{total} rows saved, but: " + " | ".join(failures))
    return total


def sync_inventory() -> bool:
    return _run_job("sync_inventory", _sync_inventory)


JOBS: dict[str, Callable[[], bool]] = {"sync_inventory": sync_inventory}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(sys.argv) != 2 or sys.argv[1] not in JOBS:
        sys.exit(f"Usage: python -m worker.jobs [{'|'.join(JOBS)}]")
    sys.exit(0 if JOBS[sys.argv[1]]() else 1)
