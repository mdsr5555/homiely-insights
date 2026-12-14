"""Worker entry point: runs scheduled jobs (PLAN.md section 7).

    python -m worker.main          run the schedule (the worker container)
    python -m worker.main --once   one sync now (listings, stock, sales, returns), then stop; works
                                   anywhere, e.g. in dev where the schedule is off

The Amazon syncs only run on a schedule where SYNC_ENABLED says so (by default production
only, APP_ENV=prod); elsewhere the worker waits idle.
"""
import logging
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler

from app.config import Settings, get_settings
from worker import jobs

log = logging.getLogger("worker")


SUPPORT_PURGE_HOUR = 3  # Support's 90-day clean-up, nightly
SUPPORT_EBAY_HOURS, SUPPORT_EBAY_MINUTES = "7-20", "5,35"  # Support → eBay: every 30 minutes, 07:05-20:35 (production, SUPPORT_EBAY_SCHEDULED)
SALES_HOURS = "*/3"  # Amazon sales: every 3 hours
EBAY_HOURS = "6,14,22"  # eBay: three times a day
USD_RATES_HOUR = 16  # USD -> GBP, daily (ECB rates)
NOTIFICATIONS_HOUR = 8  # the bell's shipment reminders: daily at 08:05, and at start-up
ADS_HOUR = 9  # Amazon Ads reports: daily at 09:20 (yesterday's are final enough by then)
AMAZON_SHIPMENTS_HOURS = "7,19"  # Shipments → Amazon shipments: 07:50 and 19:50, and at start-up


def support_jobs(scheduler, settings: Settings) -> list[str]:
    """Support's eBay queue on a schedule (every 30 minutes from 07:00 to 21:00: 07:05 to 20:35): only
    where syncs run on a schedule (production) and SUPPORT_EBAY_SCHEDULED is on. Dev uses Check now."""
    ids = []
    if settings.syncs_scheduled and settings.support_ebay_scheduled:
        scheduler.add_job(jobs.support_ebay, "cron", hour=SUPPORT_EBAY_HOURS, minute=SUPPORT_EBAY_MINUTES,
                          id="support_ebay")
        ids.append("support_ebay")
    # The carriers' claim emails: every 2 hours, 08:00-20:00 (SUPPORT_CHECK_HOURS), on production
    # with SUPPORT_CLAIMS_MAIL_SCHEDULED.
    if settings.syncs_scheduled and settings.support_claims_mail_scheduled:
        scheduler.add_job(jobs.support_claims_mail, "cron", hour=settings.support_check_hours or "8-20/2", minute=50,
                          id="support_claims_mail")
        ids.append("support_claims_mail")
    return ids


def add_jobs(scheduler, settings: Settings, now: datetime) -> list[str]:
    """Schedule the Amazon syncs if they're on here. Returns the job ids."""
    if not settings.syncs_scheduled:
        return []
    # Both also run once at startup: listings first, so every SKU exists.
    scheduler.add_job(jobs.sync_listings, "cron", hour=5, minute=0, id="sync_listings", next_run_time=now)
    scheduler.add_job(jobs.sync_inventory, "interval", hours=2, id="sync_inventory", next_run_time=now)
    # Sales for the last 3 days, every 3 hours (00:00, 03:00 … 21:00): one orders report per
    # marketplace each time. (The one-year backfill is run by hand.)
    scheduler.add_job(jobs.sync_sales, "cron", hour=SALES_HOURS, minute=0, id="sync_sales")
    # Returns (UK and FR) for the last 45 days, every morning.
    scheduler.add_job(jobs.sync_returns, "cron", hour=6, minute=30, id="sync_returns")
    # Amazon's inventory health and stranded reports (Inventory Health): Amazon updates them daily.
    scheduler.add_job(jobs.sync_inventory_health, "cron", hour=6, minute=10, id="sync_inventory_health")
    # Units Amazon lost or damaged, and its reimbursements (Lost & Damaged).
    scheduler.add_job(jobs.sync_lost_damaged, "cron", hour=6, minute=40, id="sync_lost_damaged")
    # Brand Analytics' search reports (Search & Brand): a few missing weeks each morning.
    scheduler.add_job(jobs.sync_search_brand, "cron", hour=5, minute=30, id="sync_search_brand")
    # Each product's Best Sellers Rank (Ranking): Amazon gives only today's, so read every day.
    scheduler.add_job(jobs.sync_rankings, "cron", hour=6, minute=50, id="sync_rankings")
    # Sessions, conversion and Buy Box (Sales & Traffic), and each listing's state (Listing Health).
    scheduler.add_job(jobs.sync_sales_traffic, "cron", hour=5, minute=50, id="sync_sales_traffic")
    scheduler.add_job(jobs.sync_listing_health, "cron", hour=6, minute=20, id="sync_listing_health")
    # Money for the Profit & Loss report: financial events, settlements, fee estimates.
    from worker import finance_jobs
    scheduler.add_job(finance_jobs.sync_finances, "cron", hour=7, minute=0, id="sync_finances")
    scheduler.add_job(finance_jobs.sync_settlements, "cron", hour=7, minute=20, id="sync_settlements")
    scheduler.add_job(finance_jobs.sync_fee_estimates, "cron", hour=7, minute=40, id="sync_fee_estimates")
    # Shipments → Amazon shipments (every FBA inbound shipment, UK and FR): twice a day, and once at
    # start-up (after the listings and stock, which also start then).
    scheduler.add_job(jobs.sync_amazon_shipments, "cron", hour=AMAZON_SHIPMENTS_HOURS, minute=50, id="sync_amazon_shipments",
                      next_run_time=now)
    # Amazon Ads (SP, SB, SD daily reports): does nothing until Amazon Ads is connected.
    scheduler.add_job(jobs.sync_amazon_ads, "cron", hour=ADS_HOUR, minute=20, id="sync_amazon_ads")
    return ["sync_listings", "sync_inventory", "sync_sales", "sync_returns", "sync_inventory_health", "sync_lost_damaged", "sync_search_brand",
            "sync_rankings", "sync_sales_traffic", "sync_listing_health", "sync_finances", "sync_settlements", "sync_fee_estimates", "sync_amazon_shipments", "sync_amazon_ads"]


ONCE_STEPS = (("listings", "sync_listings"), ("stock", "sync_inventory"), ("sales", "sync_sales"), ("returns", "sync_returns"))


def run_once() -> bool:
    """One sync of everything, in order, saying where it is (each step can wait minutes for
    Amazon's reports). True if all of it worked."""
    results = []
    for n, (name, job) in enumerate(ONCE_STEPS, 1):
        log.info("Step %s of %s: %s…", n, len(ONCE_STEPS), name)
        started = time.monotonic()
        ok = getattr(jobs, job)()
        results.append(ok)
        log.info("Step %s of %s: %s %s (%s)", n, len(ONCE_STEPS), name, "done" if ok else "FAILED (see above)",
                 _took(time.monotonic() - started))
    log.info("One-off sync finished: %s", "all done" if all(results) else "some steps failed")
    return all(results)


def _took(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 60 else f"{seconds // 60:.0f} min {seconds % 60:.0f} s"


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    if argv == ["--once"]:
        log.info("One-off sync (%s, marketplaces: %s)", settings.app_env, ", ".join(settings.marketplaces))
        return 0 if run_once() else 1
    if argv:
        print("Usage: python -m worker.main [--once]", file=sys.stderr)
        return 2
    tz = ZoneInfo(settings.timezone)
    # One job at a time, so two syncs never add the same new SKU at once.
    scheduler = BlockingScheduler(
        timezone=tz,
        executors={"default": ThreadPoolExecutor(1), "ebay": ThreadPoolExecutor(1)},
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600},
    )
    from worker import ebay_jobs
    scheduler.add_job(ebay_jobs.process_queue, "interval", seconds=30, id="ebay_queue",executor="ebay")
    # Manual syncs (the Sync buttons), in every environment; one at a time with the scheduled jobs.
    from worker import manual_jobs
    manual_jobs.recover_interrupted()  # any sync cut off by the restart (scheduled or Sync now): failed now, not after 3 hours
    scheduler.add_job(manual_jobs.process_queue, "interval", seconds=15, id="manual_syncs")
    # eBay sales three times a day (listings once a day), when EBAY_SYNC_ENABLED is on.
    scheduler.add_job(ebay_jobs.schedule_syncs, "cron", hour=EBAY_HOURS, minute=15, id="ebay_schedule", executor="ebay")
    # USD -> GBP (ECB) for Products -> Product cost, in every environment: at startup and daily,
    # after the ECB publishes (about 16:00 CET).
    from worker import finance_jobs
    scheduler.add_job(finance_jobs.sync_usd_rates, "cron", hour=USD_RATES_HOUR, minute=30, id="usd_rates",
                      next_run_time=datetime.now(tz))
    # The bell's shipment reminders (in-app only, no email), in every environment.
    scheduler.add_job(jobs.shipment_notifications, "cron", hour=NOTIFICATIONS_HOUR, minute=5, id="shipment_notifications",
                      next_run_time=datetime.now(tz))
    # Amazon Ads reports Amazon has finished (it can take hours), every environment: only calls
    # Amazon when some are waiting.
    scheduler.add_job(jobs.collect_amazon_ads, "interval", minutes=15, id="collect_amazon_ads")
    # Support keeps buyer data 90 days at most (app/support/privacy.py), in every environment.
    scheduler.add_job(jobs.support_purge, "cron", hour=SUPPORT_PURGE_HOUR, minute=40, id="support_purge",
                      next_run_time=datetime.now(tz))
    support_jobs(scheduler, settings)
    if add_jobs(scheduler, settings, datetime.now(tz)):
        log.info("Worker started (%s, marketplaces: %s)", settings.app_env, ", ".join(settings.marketplaces))
    else:
        log.info(
            "Worker started (%s): scheduled Amazon syncs are off (SYNC_ENABLED). "
            "For a one-off sync: python -m worker.main --once", settings.app_env,
        )
    scheduler.start()  # with no jobs it just waits
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
