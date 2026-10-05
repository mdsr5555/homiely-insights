"""Worker entry point: runs scheduled jobs (PLAN.md section 7)."""
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler

from app.config import get_settings
from worker import jobs

log = logging.getLogger("worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    # One job at a time, so two syncs never add the same new SKU at once.
    scheduler = BlockingScheduler(
        timezone=tz,
        executors={"default": ThreadPoolExecutor(1)},
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600},
    )
    now = datetime.now(tz)
    # Both also run once at startup: listings first, so every SKU exists.
    scheduler.add_job(jobs.sync_listings, "cron", hour=5, minute=0, id="sync_listings", next_run_time=now)
    scheduler.add_job(jobs.sync_inventory, "interval", hours=2, id="sync_inventory", next_run_time=now)
    # Sales for the last 3 days, every morning. (The one-year backfill is run by hand.)
    scheduler.add_job(jobs.sync_sales, "cron", hour=6, minute=0, id="sync_sales")
    log.info("Worker started (marketplaces: %s)", ", ".join(settings.marketplaces))
    scheduler.start()


if __name__ == "__main__":
    main()
