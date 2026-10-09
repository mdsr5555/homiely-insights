"""Durable eBay work queue; runs separately from Amazon jobs."""
from datetime import UTC, datetime, timedelta
from sqlalchemy import select, update
from app.config import get_settings
from app.db import session_scope
from app.ebay_models import EbayAccount, EbaySyncRun
from app.services.ebay import sync, configuration

def process_queue():
    with session_scope() as db:
        # Interrupted workers do not leave accounts locked forever. Imports are idempotent.
        db.execute(update(EbaySyncRun).where(EbaySyncRun.status=='running',EbaySyncRun.started_at<datetime.now(UTC)-timedelta(hours=6)).values(status='failed',error='Worker interrupted. Retry the synchronisation.',finished_at=datetime.now(UTC)))
        run=db.scalar(select(EbaySyncRun).where(EbaySyncRun.status=='queued').order_by(EbaySyncRun.id).with_for_update(skip_locked=True))
        if run is None:return
        claimed=db.execute(update(EbaySyncRun).where(EbaySyncRun.id==run.id,EbaySyncRun.status=='queued').values(status='running',started_at=datetime.now(UTC)))
        if claimed.rowcount!=1:return
        db.commit();sync(db,run)

def schedule_syncs():
    if not get_settings().ebay_sync_enabled:return
    with session_scope() as db:
        config=configuration(db)
        if not config.ebay_configured:return
        for account in db.scalars(select(EbayAccount).where(EbayAccount.status=='connected',EbayAccount.environment==config.ebay_environment).with_for_update()):
            if db.scalar(select(EbaySyncRun.id).where(EbaySyncRun.account_id==account.id,EbaySyncRun.status.in_(['queued','running']))):continue
            if not account.listings_synced_at or account.listings_synced_at.replace(tzinfo=UTC)<datetime.now(UTC)-timedelta(days=1):kind='listings'
            else:kind='sales'
            db.add(EbaySyncRun(account_id=account.id,kind=kind))
