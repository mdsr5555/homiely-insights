"""Dev syncs by hand only: no scheduled Amazon or eBay syncs on dev whatever the flags. The Sync now
buttons (Connected accounts; production too since v0.9.2) run one at a time (a lock), each at most
once every 10 minutes, and record the result and the API calls used."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.ebay_models import EbaySyncRun
from app.models import ManualSync, SyncRun
from app.services import api_calls, manual_sync

from .test_ebay import account, configured  # noqa: F401


class FakeScheduler:
    def __init__(self):
        self.ids = []

    def add_job(self, *args, **kwargs):
        self.ids.append(kwargs["id"])


@pytest.fixture
def on_dev(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "dev")
    monkeypatch.setattr(settings, "sync_enabled", True)  # flags set: dev still doesn't schedule
    monkeypatch.setattr(settings, "ebay_sync_enabled", True)
    return settings


def test_no_scheduled_jobs_on_dev_even_with_the_sync_flags(on_dev, db, configured):
    from worker import ebay_jobs
    from worker.main import add_jobs

    scheduler = FakeScheduler()
    assert add_jobs(scheduler, on_dev, datetime.now(UTC)) == [] and scheduler.ids == []
    a = account(db)
    db.commit()
    ebay_jobs.schedule_syncs()  # would queue eBay syncs if scheduling were on
    assert db.scalar(select(func.count()).select_from(EbaySyncRun).where(EbaySyncRun.account_id == a.id)) == 0


def test_production_keeps_its_schedules(monkeypatch):
    from worker.main import add_jobs

    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "sync_enabled", None)
    scheduler = FakeScheduler()
    assert len(add_jobs(scheduler, settings, datetime.now(UTC))) == 14 and "sync_rankings" in scheduler.ids and "sync_listing_health" in scheduler.ids
    monkeypatch.setattr(settings, "ebay_sync_enabled", True)
    assert settings.ebay_syncs_scheduled


def test_one_sync_at_a_time_and_double_clicks_queue_once(on_dev, logged_in, db):
    first = logged_in.post("/accounts/sync/sync_sales", follow_redirects=True)
    assert "Amazon sales: sync queued" in first.text
    again = logged_in.post("/accounts/sync/sync_sales", follow_redirects=True)  # a double click
    other = logged_in.post("/accounts/sync/sync_inventory", follow_redirects=True)
    assert "One sync at a time" in again.text and "One sync at a time" in other.text
    assert db.scalar(select(func.count()).select_from(ManualSync)) == 1
    page = logged_in.get("/accounts/amazon").text
    assert "data-busy" in page and "location.reload" in page  # progress: refreshes while it runs
    assert page.count("<button disabled") >= page.count("data-sync-now=") > 0  # every Sync now waits


def test_rate_limit_each_sync_once_every_ten_minutes(on_dev, db):
    row = manual_sync.request(db, "sync_sales", None)
    row.status = "success"
    db.commit()
    with pytest.raises(manual_sync.ManualSyncError, match="less than 10 minutes ago"):
        manual_sync.request(db, "sync_sales", None)
    assert manual_sync.request(db, "sync_listings", None)  # another kind is fine
    db.rollback()
    row.requested_at = datetime.now(UTC) - timedelta(minutes=11)
    db.commit()
    assert manual_sync.request(db, "sync_sales", None).status == "queued"


def test_the_worker_runs_it_and_records_rows_and_api_calls(on_dev, db, monkeypatch):
    from worker import jobs, manual_jobs

    def fake_inventory():
        for _ in range(3):
            api_calls.count("amazon")
        with __import__("app.db", fromlist=["session_scope"]).session_scope() as s:
            s.add(SyncRun(job="sync_inventory", started_at=datetime.now(UTC), finished_at=datetime.now(UTC),
                          status="success", rows=42))
        return True

    monkeypatch.setattr(jobs, "sync_inventory", fake_inventory)
    manual_sync.request(db, "sync_inventory", None)
    db.commit()
    sync_id = manual_jobs.process_queue()
    db.expire_all()
    row = db.get(ManualSync, sync_id)
    assert (row.status, row.rows, row.api_calls, row.error) == ("success", 42, 3, None)
    assert manual_jobs.process_queue() is None  # nothing else queued
    assert manual_sync.busy(db) is None


def test_ebay_sync_buttons_follow_the_same_rules(on_dev, logged_in, db, configured):
    a = account(db)
    db.commit()
    form = {"kind": "sales", "form_token": "t1"}
    assert "eBay sync queued" in logged_in.post(f"/ebay/{a.id}/sync", data=form, follow_redirects=True).text
    blocked = logged_in.post("/accounts/sync/sync_sales", follow_redirects=True).text
    assert "eBay sales is queued" in blocked  # one at a time, Amazon or eBay
    run = db.scalar(select(EbaySyncRun))
    run.status = "success"
    db.commit()
    again = logged_in.post(f"/ebay/{a.id}/sync", data={"kind": "sales", "form_token": "t2"}, follow_redirects=True).text
    assert "less than 10 minutes ago" in again
    assert db.scalar(select(func.count()).select_from(EbaySyncRun)) == 1


def test_production_has_sync_now_too_with_the_same_rules(monkeypatch, logged_in, db):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "sync_enabled", None)
    assert settings.syncs_scheduled
    page = logged_in.get("/accounts/amazon").text
    assert 'action="/accounts/sync/sync_sales"' in page and "Every 3 hours" in page  # the schedule, and Sync now
    response = logged_in.post("/accounts/sync/sync_sales", follow_redirects=True)
    assert "sync queued" in response.text and db.scalar(select(func.count()).select_from(ManualSync)) == 1
    assert "One sync at a time" in logged_in.post("/accounts/sync/sync_inventory", follow_redirects=True).text


def test_amazon_shipments_sync_is_on_connected_accounts(logged_in, db, monkeypatch):
    from app.services import manual_sync
    from worker import manual_jobs
    assert {"sync_amazon_shipments", "sync_settlements"} <= set(manual_sync.AMAZON_JOBS) <= set(manual_jobs._jobs())
    page = logged_in.get("/shipments/amazon").text
    assert "manual-syncs" not in page and 'href="/accounts/amazon"' in page
    assert 'action="/accounts/sync/sync_amazon_shipments"' in logged_in.get("/accounts/amazon").text
    # An old form posting to Settings lands on Connected accounts, queueing nothing.
    old = logged_in.post("/settings/manual-syncs/sync_sales", follow_redirects=False)
    assert old.headers["location"] == "/accounts/amazon" and db.scalar(select(func.count()).select_from(ManualSync)) == 0


def test_a_sync_cut_off_by_a_restart_is_failed_when_the_worker_starts(db):
    from worker import manual_jobs

    now = datetime.now(UTC)
    db.add(ManualSync(job="sync_amazon_ads", status="running", requested_at=now, started_at=now))
    db.add(ManualSync(job="sync_sales", status="queued", requested_at=now))
    db.add(SyncRun(job="sync_amazon_ads", status="running", started_at=now))
    db.add(SyncRun(job="sync_listings", status="running", started_at=now))  # a scheduled one, cut off too
    db.add(SyncRun(job="sync_inventory", status="success", started_at=now, finished_at=now))
    db.commit()
    assert manual_jobs.recover_interrupted() == 3  # the manual sync, its run and the scheduled run
    db.expire_all()
    assert [(m.job, m.status) for m in db.scalars(select(ManualSync).order_by(ManualSync.id))] == [
        ("sync_amazon_ads", "failed"), ("sync_sales", "queued")]
    assert {r.job: (r.status, r.error) for r in db.scalars(select(SyncRun))} == {
        "sync_amazon_ads": ("failed", manual_jobs.INTERRUPTED), "sync_listings": ("failed", manual_jobs.INTERRUPTED),
        "sync_inventory": ("success", None)}
    assert manual_jobs.recover_interrupted() == 0


def test_history_shows_who_asked_how_long_and_the_result(db, logged_in):
    now = datetime.now(UTC)
    db.add(SyncRun(job="sync_amazon_ads", status="success", rows=42, started_at=now - timedelta(hours=5),
                   finished_at=now - timedelta(hours=5) + timedelta(minutes=7)))  # the schedule
    db.add(ManualSync(job="sync_amazon_ads", status="failed", requested_by_name="Olivia Owner", requested_at=now - timedelta(hours=1),
                      started_at=now - timedelta(hours=1), finished_at=now - timedelta(minutes=50), error="Amazon said 400"))
    db.add(SyncRun(job="sync_amazon_ads", status="failed", started_at=now - timedelta(hours=1) + timedelta(seconds=1),
                   finished_at=now - timedelta(minutes=50), error="Amazon said 400"))
    db.add(ManualSync(job="sync_amazon_ads", status="queued", requested_by_name="Olivia Owner", requested_at=now))
    db.commit()
    rows = manual_sync.history(db, "sync_amazon_ads")
    assert [(r.status, r.by) for r in rows] == [("queued", "Olivia Owner"), ("failed", "Olivia Owner"), ("success", "Schedule")]
    assert rows[1].minutes == 9 and rows[1].error == "Amazon said 400" and rows[2].rows == 42 and rows[2].minutes == 7
    db.add(SyncRun(job="support_ebay", status="running", started_at=now))
    db.commit()
    page = logged_in.get("/support/ebay").text
    assert "data-sync-history" in page and "data-sync-pending" in page and "Schedule" in page


def test_a_scheduled_run_cut_off_by_a_restart_no_longer_greys_out_sync_now(db):
    from app.services import manual_sync
    from worker import manual_jobs

    db.add(SyncRun(job="sync_listings", status="running", started_at=datetime.now(UTC) - timedelta(minutes=5)))
    db.commit()
    assert manual_sync.busy(db)  # before: Sync now waits, up to 3 hours
    manual_jobs.recover_interrupted()
    db.expire_all()
    assert manual_sync.busy(db) is None
