"""Runs the manual Amazon syncs people ask for with the Sync buttons (app/services/manual_sync.py),
one at a time, recording the result, the rows and the API calls used. Checked every 15 seconds
in every environment; on production it shares the scheduled jobs' single thread, so a manual
sync never overlaps a scheduled one.
"""
import logging
from datetime import UTC, datetime

from sqlalchemy import select, update

from app.db import session_scope
from app.models import ManualSync, SyncRun
from app.services.api_calls import counting
from app.services.manual_sync import STALE

log = logging.getLogger(__name__)


def _jobs() -> dict:
    from worker import finance_jobs, jobs

    return {"sync_inventory": jobs.sync_inventory, "sync_sales": jobs.sync_sales, "sync_listings": jobs.sync_listings,
            "sync_returns": jobs.sync_returns, "sync_inventory_health": jobs.sync_inventory_health,
            "sync_lost_damaged": jobs.sync_lost_damaged,
            "sync_search_brand": jobs.sync_search_brand, "sync_rankings": jobs.sync_rankings, "sync_sales_traffic": jobs.sync_sales_traffic, "sync_listing_health": jobs.sync_listing_health, "sync_finances": finance_jobs.sync_finances,
            "sync_settlements": finance_jobs.sync_settlements, "sync_amazon_shipments": jobs.sync_amazon_shipments,
            "sync_amazon_ads": jobs.sync_amazon_ads, "support_ebay": jobs.support_ebay,
            "support_claims_mail": jobs.support_claims_mail}


INTERRUPTED = "Interrupted (the worker restarted)."


def recover_interrupted() -> int:
    """At the worker's start: every sync still "running" was cut off by the restart (only this
    worker runs them: Sync now and the schedule alike), so it's failed now, and the Sync now buttons
    work again at once instead of after STALE. A job started by hand in another container that is
    in fact still going writes its own result over this when it ends. Returns the runs marked."""
    now = datetime.now(UTC)
    with session_scope() as db:
        jobs = set(db.scalars(select(ManualSync.job).where(ManualSync.status == "running")))
        jobs |= set(db.scalars(select(SyncRun.job).where(SyncRun.status == "running")))
        if not jobs:
            return 0
        count = db.execute(update(ManualSync).where(ManualSync.status == "running")
                           .values(status="failed", finished_at=now, error=INTERRUPTED)).rowcount
        count += db.execute(update(SyncRun).where(SyncRun.status == "running")
                            .values(status="failed", finished_at=now, error=INTERRUPTED)).rowcount
    log.info("Marked %s run(s) interrupted by the restart: %s", count, ", ".join(sorted(jobs)))
    return count


def process_queue() -> int | None:
    """Run the oldest queued manual sync, if any. Returns its id."""
    now = datetime.now(UTC)
    with session_scope() as db:
        # A worker that died mid-run leaves its sync "running": after a while it's failed, so
        # the buttons work again.
        db.execute(update(ManualSync).where(ManualSync.status == "running", ManualSync.started_at < now - STALE)
                   .values(status="failed", finished_at=now, error=INTERRUPTED))
        row = db.scalar(select(ManualSync).where(ManualSync.status == "queued").order_by(ManualSync.id)
                        .with_for_update(skip_locked=True).limit(1))
        if row is None:
            return None
        claimed = db.execute(update(ManualSync).where(ManualSync.id == row.id, ManualSync.status == "queued")
                             .values(status="running", started_at=now)).rowcount
        if not claimed:
            return None
        sync_id, job = row.id, row.job
    work = _jobs().get(job)
    ok, calls = False, {}
    if work is not None:
        with counting() as calls:
            ok = work()
    with session_scope() as db:
        record = db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()).limit(1))
        started = record.started_at if record else None
        if started is not None and (started.replace(tzinfo=UTC) if started.tzinfo is None else started) < now:
            record = None  # an older run: this one didn't get as far as recording itself
        row = db.get(ManualSync, sync_id)
        row.status = "success" if ok else "failed"
        row.finished_at = datetime.now(UTC)
        row.rows = record.rows if record else None
        row.api_calls = calls.get("amazon", 0)
        if ok:
            row.error = None
        elif work is None:
            row.error = f"Unknown sync: {job}"
        else:
            row.error = (record.error if record and record.error else "Failed: see the worker's log.")
    log.info("Manual %s %s (%s API calls)", job, "finished" if ok else "failed", calls.get("amazon", 0))
    return sync_id
