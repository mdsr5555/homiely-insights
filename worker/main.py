"""Worker entry point: runs scheduled jobs (PLAN.md section 7)."""
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler

from app.config import get_settings
from worker import jobs

log = logging.getLogger("worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    tz = ZoneInfo(get_settings().timezone)
    scheduler = BlockingScheduler(timezone=tz)
    scheduler.add_job(
        jobs.sync_inventory,
        "interval",
        hours=2,
        id="sync_inventory",
        next_run_time=datetime.now(tz),  # also run once at startup
        max_instances=1,
        coalesce=True,
    )
    log.info("Worker started")
    scheduler.start()


if __name__ == "__main__":
    main()
