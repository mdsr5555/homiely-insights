"""Manual syncs: the Sync now buttons (Connected accounts), the only way dev syncs (it shares
production's eBay and Amazon keysets and so their quotas). Production keeps its schedules and has
the buttons too, for a sync in between (since v0.9.2); the same rules hold everywhere.

- One at a time: a sync can't be asked for while another (manual or scheduled, Amazon or eBay)
  is queued or running; asking takes a database lock, so a double click can't sneak in twice.
- Rate-limited: each kind of sync at most once every MANUAL_SYNC_MIN_MINUTES (10 by default).
- Run by the worker (worker/manual_jobs.py, every 15 seconds), which records the result, the
  rows and the API calls used. eBay syncs keep their own queue (ebay_sync_runs) and are checked
  here before they're queued.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ebay_models import EbaySyncRun
from app.models import ManualSync, SyncRun, User

AMAZON_JOBS = {"sync_inventory": "Amazon inventory", "sync_sales": "Amazon sales", "sync_listings": "Amazon listings",
               "sync_returns": "Amazon returns", "sync_inventory_health": "Amazon inventory health",
               "sync_lost_damaged": "Amazon lost & damaged (reimbursements)",
               "sync_search_brand": "Amazon search (Brand Analytics)", "sync_rankings": "Amazon rankings (Best Sellers Rank)", "sync_sales_traffic": "Amazon sales & traffic", "sync_listing_health": "Amazon listing health", "sync_finances": "Amazon finances",
               "sync_settlements": "Amazon settlements (payouts)", "sync_amazon_shipments": "Amazon shipments (FBA inbound)",
               "sync_amazon_ads": "Amazon Ads reports"}
# Support's Check now (app/support/ebay/cases.py): reads eBay's cases and asks Claude, so it's
# allowed where syncs run on a schedule too.
SUPPORT_JOBS = {"support_ebay": "Support: eBay cases", "support_claims_mail": "Support: carriers' claim emails"}
JOBS = {**AMAZON_JOBS, **SUPPORT_JOBS}
EBAY_KINDS = {"listings": "eBay listings", "sales": "eBay sales", "resync": "eBay orders re-read", "finances": "eBay fees", "ads": "eBay ad data", "returns": "eBay returns", "limits": "eBay API limits check"}
LOCK_ID = 741036
STALE = timedelta(hours=3)


class ManualSyncError(ValueError):
    """Shown to the person; nothing was queued."""


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _lock(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})


def busy(db: Session) -> str | None:
    """What's running or waiting, if anything (a reason not to start another sync)."""
    now = _now()
    manual = db.scalar(select(ManualSync).where(ManualSync.status.in_(("queued", "running")),
                                                ManualSync.requested_at >= now - STALE).limit(1))
    if manual is not None:
        return f"{JOBS.get(manual.job, manual.job)} is {manual.status}"
    run = db.scalar(select(EbaySyncRun).where(EbaySyncRun.status.in_(("queued", "running")),
                                              EbaySyncRun.started_at >= now - STALE).limit(1))
    if run is not None:
        return f"{EBAY_KINDS.get(run.kind, 'eBay ' + run.kind)} is {run.status}"
    scheduled = db.scalar(select(SyncRun).where(SyncRun.status == "running", SyncRun.started_at >= now - STALE).limit(1))
    if scheduled is not None:
        return f"{JOBS.get(scheduled.job, scheduled.job)} is running"
    return None


def _minutes() -> int:
    return max(0, get_settings().manual_sync_min_minutes)


def _wait(last: datetime | None) -> int:
    """Whole minutes still to wait before the same sync again (0: it can run)."""
    if last is None:
        return 0
    left = _aware(last) + timedelta(minutes=_minutes()) - _now()
    return max(0, -(-int(left.total_seconds()) // 60))


def amazon_wait(db: Session, job: str) -> int:
    return _wait(db.scalar(select(ManualSync.requested_at).where(ManualSync.job == job)
                           .order_by(ManualSync.requested_at.desc()).limit(1)))


def ebay_wait(db: Session, account_id: int, kind: str) -> int:
    return _wait(db.scalar(select(EbaySyncRun.started_at).where(EbaySyncRun.account_id == account_id, EbaySyncRun.kind == kind)
                           .order_by(EbaySyncRun.started_at.desc()).limit(1)))


def _check(db: Session, label: str, wait: int) -> None:
    reason = busy(db)
    if reason:
        raise ManualSyncError(f"Not started: {reason}. One sync at a time: try again when it has finished.")
    if wait:
        raise ManualSyncError(f"Not started: {label} ran less than {_minutes()} minutes ago. Try again in "
                              f"{wait} minute{'s' if wait != 1 else ''}.")


def request(db: Session, job: str, user: User | None) -> ManualSync:
    """Queue an Amazon sync (or Support's check) for the worker (the caller commits)."""
    if job not in JOBS:
        raise ManualSyncError("Unknown sync.")
    _lock(db)
    _check(db, JOBS[job], amazon_wait(db, job))
    row = ManualSync(job=job, status="queued", requested_by=user.id if user else None,
                     requested_by_name=(user.name or user.email) if user else None, requested_at=_now())
    db.add(row)
    db.flush()
    return row


def check_ebay(db: Session, account_id: int, kind: str) -> None:
    """Before an eBay sync is queued: the same lock, one-at-a-time and rate-limit rules."""
    _lock(db)
    _check(db, EBAY_KINDS.get(kind, "eBay " + kind), ebay_wait(db, account_id, kind))


def recent(db: Session, limit: int = 10) -> list[ManualSync]:
    return list(db.scalars(select(ManualSync).order_by(ManualSync.id.desc()).limit(limit)))


def active(db: Session) -> bool:
    return db.scalar(select(ManualSync.id).where(or_(ManualSync.status == "queued", ManualSync.status == "running"),
                                                 ManualSync.requested_at >= _now() - STALE).limit(1)) is not None


@dataclass
class HistoryRow:
    asked_at: datetime | None  # when someone pressed the button (None: the schedule)
    by: str  # who asked, or "Schedule"
    started_at: datetime | None
    finished_at: datetime | None
    status: str  # queued, running, success, failed
    rows: int | None
    error: str | None
    label: str = ""  # which sync, where several are shown together (history_many)

    @property
    def minutes(self) -> int | None:
        """How long it took (or has been running), in whole minutes."""
        if self.started_at is None:
            return None
        end = _aware(self.finished_at) or _now()
        return max(0, int((end - _aware(self.started_at)).total_seconds() // 60))


def history(db: Session, job: str, limit: int = 10, also: dict[str, str] | None = None) -> list[HistoryRow]:
    """A job's recent runs, newest first: scheduled and asked-for ones (who asked, when it ran, how
    long, the result), and one still waiting in the queue. `also`: other jobs shown with it, by
    the label shown instead of "Schedule" (e.g. collecting Amazon Ads reports)."""
    also = also or {}
    runs = list(db.scalars(select(SyncRun).where(SyncRun.job.in_((job, *also))).order_by(SyncRun.started_at.desc()).limit(limit)))
    asked = list(db.scalars(select(ManualSync).where(ManualSync.job == job).order_by(ManualSync.requested_at.desc())
                            .limit(limit * 2)))
    rows, used = [], set()
    for m in asked:
        if m.status == "queued":
            rows.append(HistoryRow(m.requested_at, m.requested_by_name or "Someone", None, None, "queued", None, None))
            used.add(m.id)
    for run in runs:
        start = _aware(run.started_at)
        match = None if run.job != job else next((m for m in asked if m.id not in used and m.started_at is not None
                      and abs((_aware(m.started_at) - start).total_seconds()) < 120), None)
        if match is not None:
            used.add(match.id)
        rows.append(HistoryRow(match.requested_at if match else None,
                               (match.requested_by_name or "Someone") if match else also.get(run.job, "Schedule"),
                               run.started_at, run.finished_at, run.status, run.rows,
                               run.error or (match.error if match else None)))
    # An asked-for sync whose run wasn't recorded (e.g. interrupted before it started recording).
    for m in asked:
        if m.id not in used and m.status in ("running", "failed") and len(rows) < limit:
            rows.append(HistoryRow(m.requested_at, m.requested_by_name or "Someone", m.started_at, m.finished_at, m.status,
                                   m.rows, m.error))
    rows.sort(key=lambda r: _aware(r.started_at or r.asked_at) or _now(), reverse=True)
    return rows[:limit]


def history_many(db: Session, jobs: list[str], labels: dict[str, str] | None = None, limit: int = 15) -> list[HistoryRow]:
    """Several jobs' recent runs together, newest first, each labelled with its sync."""
    labels = labels or JOBS
    rows = []
    for job in jobs:
        for row in history(db, job, limit):
            row.label = labels.get(job, job)
            rows.append(row)
    rows.sort(key=lambda r: _aware(r.started_at or r.asked_at) or _now(), reverse=True)
    return rows[:limit]
