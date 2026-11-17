"""Durable eBay work queue; runs separately from Amazon jobs."""
from datetime import UTC, datetime, timedelta
from sqlalchemy import select, update, text
from app.config import get_settings
from app.db import session_scope, get_engine
from app.ebay_models import EbayAccount, EbaySyncRun
from app.services.api_calls import counting
from app.services.ebay import EbayError, sync, configuration, enqueue, listings_due, recheck

def record_calls(db,run_id,calls):
    """Keep the API calls a run made in its summary (shown with the run on Products -> eBay)."""
    import json
    run=db.get(EbaySyncRun,run_id)
    if run is None:return
    summary=json.loads(run.summary) if run.summary else {}
    summary['API calls']=calls;run.summary=json.dumps(summary);db.commit()


def process_queue():
    # A session advisory lock survives importer commits. PostgreSQL releases it
    # automatically if a worker dies; a replacement can safely recover its jobs.
    with get_engine().connect() as guard:
        postgres=guard.dialect.name=='postgresql'
        if postgres and not guard.scalar(text('SELECT pg_try_advisory_lock(741035)')):return
        try:
            _process_queue(recover=postgres)
        finally:
            if postgres:guard.execute(text('SELECT pg_advisory_unlock(741035)'))


def _process_queue(recover=False):
    with session_scope() as db:
        # Interrupted workers do not leave accounts locked forever. Imports are idempotent.
        stale=select(EbaySyncRun).where(EbaySyncRun.status=='running')
        if not recover:stale=stale.where(EbaySyncRun.started_at<datetime.now(UTC)-timedelta(hours=6))
        for interrupted in db.scalars(stale):
            interrupted.status='queued';interrupted.error=None
        run=db.scalar(select(EbaySyncRun).where(EbaySyncRun.status=='queued').order_by(EbaySyncRun.id).with_for_update(skip_locked=True))
        if run is None:return
        claimed=db.scalar(update(EbaySyncRun).where(EbaySyncRun.id==run.id,EbaySyncRun.status=='queued').values(status='running',started_at=datetime.now(UTC)).returning(EbaySyncRun.id))
        if claimed is None:return
        db.commit()
        with counting() as calls:sync(db,run)
        record_calls(db,run.id,calls.get('ebay',0))

def schedule_syncs():
    if not get_settings().ebay_syncs_scheduled:return  # never on dev: manual syncs only
    with session_scope() as db:
        try:config=configuration(db)
        except EbayError:return  # e.g. a production keyset outside production
        if not config.ebay_configured:return
        # Marked "reconnect required" by a refused fees or ads call (before v0.7.2) while the refresh
        # token still works: connected again, so its sales sync on schedule.
        for account in list(db.scalars(select(EbayAccount).where(EbayAccount.status=='reconnect_required',EbayAccount.environment==config.ebay_environment).with_for_update())):
            recheck(db,account)
        for account in db.scalars(select(EbayAccount).where(EbayAccount.status=='connected',EbayAccount.environment==config.ebay_environment).with_for_update()):
            from app.services.ebay_finances import has_scope
            from app.services import ebay_ads
            # ads: reads only what's due (a provisional month once a day, finished months never again).
            from app.services import ebay_returns
            for kind in ('listings','sales')+(('finances',) if has_scope(account) else ())+(('ads',) if ebay_ads.has_scope(account) else ())+('returns',):
                if kind=='listings':
                    # Once per eBay day; after a 518, not again until eBay's daily reset.
                    if listings_due(db,account):enqueue(db,account,kind)
                    continue
                if kind=='returns':  # once a day is plenty (a refusal is tried again the next day)
                    if ebay_returns.due(db,account):enqueue(db,account,kind)
                    continue
                last=db.scalar(select(EbaySyncRun).where(EbaySyncRun.account_id==account.id,EbaySyncRun.kind==kind).order_by(EbaySyncRun.id.desc()).limit(1))
                # Quota failures require a deliberate retry after the reset;
                # no reset time is guessed and scheduled calls stay paused.
                if last and last.status=='failed' and last.error and ('quota' in last.error.lower() or 'call limit' in last.error.lower()):continue
                enqueue(db,account,kind)
