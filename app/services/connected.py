"""Connected accounts (account menu): each outside account the app talks to, how it's connected,
its syncs (schedule, last run, Sync now) and their history, in one place. The data pages
(Products → eBay products, Reports → Amazon → Advertising) only say whether it's connected.

Nothing here changes how syncs run: the buttons queue the same manual syncs (manual_sync.py: one
at a time, each at most every MANUAL_SYNC_MIN_MINUTES), and the worker's schedule is unchanged.
"""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SyncRun
from app.services import manual_sync

TABS = {"ebay": "eBay", "amazon": "Amazon", "support": "Support AI", "other": "Other"}

# What the worker's schedule does (worker/main.py), in words, where syncs are scheduled.
AMAZON_SCHEDULE = {
    "sync_inventory": "Every 2 hours",
    "sync_sales": "Every 3 hours (00:00, 03:00 … 21:00)",
    "sync_listings": "Daily 05:00",
    "sync_returns": "Daily 06:30",
    "sync_inventory_health": "Daily 06:10",
    "sync_lost_damaged": "Daily 06:40",
    "sync_search_brand": "Daily 05:30 (a few weeks a run)",
    "sync_rankings": "Daily 06:50",
    "sync_sales_traffic": "Daily 05:50 (a few days by product a run)",
    "sync_listing_health": "Daily 06:20",
    "sync_finances": "Daily 07:00",
    "sync_settlements": "Daily 07:20",
    "sync_fee_estimates": "Daily 07:40",
    "sync_amazon_shipments": "07:50 and 19:50",
    "sync_amazon_ads": "Daily 09:20",
}
# Seller Central (SP-API) jobs, in the order shown. Fee estimates has no button (it follows the
# listings and is cheap to wait for).
SELLER_JOBS = ["sync_inventory", "sync_sales", "sync_listings", "sync_returns", "sync_inventory_health", "sync_lost_damaged", "sync_search_brand", "sync_rankings", "sync_sales_traffic", "sync_listing_health", "sync_finances", "sync_settlements",
               "sync_amazon_shipments", "sync_fee_estimates"]
LABELS = {**manual_sync.JOBS, "sync_fee_estimates": "Amazon fee estimates", "collect_amazon_ads": "Amazon Ads reports collected",
          "sync_usd_rates": "Exchange rates (USD → GBP)",
          "shipment_notifications": "Shipment reminders (the bell)", "support_purge": "Support: 90-day clean-up"}
# Jobs that run in every copy, whatever SYNC_ENABLED says (worker/main.py).
BACKGROUND = {"sync_usd_rates": "Daily 16:30, and at start-up", "shipment_notifications": "Daily 08:05, and at start-up",
              "collect_amazon_ads": "Every 15 minutes (only when Amazon is still making reports)",
              "support_purge": "Nightly 03:40, and at start-up"}
EBAY_SCHEDULE = "Sales 06:15, 14:15 and 22:15; listings once a day"


@dataclass
class JobRow:
    job: str
    label: str
    schedule: str
    last: SyncRun | None  # the latest run, whatever its result
    last_success: SyncRun | None
    wait: int  # minutes before Sync now can be asked again (0: now)
    button: bool  # has a Sync now button


def _latest(db: Session, job: str, success: bool = False) -> SyncRun | None:
    statement = select(SyncRun).where(SyncRun.job == job)
    if success:
        statement = statement.where(SyncRun.status == "success")
    return db.scalar(statement.order_by(SyncRun.id.desc()).limit(1))


def job_rows(db: Session, jobs: list[str], schedules: dict[str, str]) -> list[JobRow]:
    scheduled = get_settings().syncs_scheduled
    rows = []
    for job in jobs:
        button = job in manual_sync.JOBS
        schedule = schedules.get(job, "") if scheduled or job in BACKGROUND else "Not scheduled in this copy: Sync now only"
        rows.append(JobRow(job, LABELS.get(job, job), schedule, _latest(db, job), _latest(db, job, success=True),
                           manual_sync.amazon_wait(db, job) if button else 0, button))
    return rows


@dataclass
class Setting:
    name: str
    value: str
    ok: bool | None = None  # True: set up / on; False: missing / off; None: just information


def server_settings() -> list[Setting]:
    """What the server's settings file (.env) says, without any secret: only whether it's set."""
    s = get_settings()
    yes = lambda secret: bool(secret.get_secret_value().strip())  # noqa: E731
    return [
        Setting("This copy", {"prod": "Production", "dev": "Dev (a test copy)"}.get(s.app_env, s.app_env)),
        Setting("Address", s.base_url),
        Setting("Time zone", s.timezone),
        Setting("Amazon marketplaces", ", ".join(s.marketplaces)),
        Setting("Amazon syncs on a schedule", "On" if s.syncs_scheduled else "Off (Sync now only)", s.syncs_scheduled),
        Setting("eBay syncs on a schedule", "On" if s.ebay_syncs_scheduled else "Off (Sync now only)", s.ebay_syncs_scheduled),
        Setting("Sync now: at most once every", f"{s.manual_sync_min_minutes} minutes per sync, one sync at a time"),
        Setting("Amazon Seller Central keys (SP-API)", "Set" if yes(s.sp_refresh_token) else "Not set", yes(s.sp_refresh_token)),
        Setting("Amazon Ads keys", "Set" if s.amazon_ads_configured else "Not set", s.amazon_ads_configured),
        Setting("eBay developer keys", "Set on the server" if yes(s.ebay_client_id) else "Saved in the app (eBay → set-up)",
                None),
        Setting("Email (SMTP)", ("On" if s.is_prod else f"On, all redirected to {s.mail_redirect_to}") if s.smtp_configured
                else "Off: links are shown on screen", s.smtp_configured),
        Setting("Alert emails go to", s.alert_emails or "Nobody set", bool(s.alert_emails.strip()) or None),
        Setting("Asana", "On" if s.asana_configured else ("Off" if not s.asana_on else "On, but its keys aren't set"),
                s.asana_configured if s.asana_on else None),
        Setting("HR file encryption", "Set" if yes(s.hr_encryption_key) else "Not set", yes(s.hr_encryption_key)),
    ]


# Connected accounts → eBay: every eBay sync in one table. The seller's syncs (ebay_sync_runs) and
# Support's checks: cases, customer messages and eBay's notices (sync_runs; all three run in Check now).
EBAY_KINDS = {"sales": "Sales (orders)", "listings": "Listings", "finances": "Fees and ad charges",
              "ads": "Promoted Listings reports", "returns": "Returns and cases", "limits": "API limits check"}


@dataclass
class EbaySync:
    key: str
    label: str
    status: str | None  # success / failed / running / queued; None: never run, or not switched on
    started_at: datetime | None
    took: str  # how long it ran, in words ("" when not finished)
    rows: int | None
    result: str  # the error, or a short note
    last_success_at: datetime | None
    off: str = ""  # why it isn't running at all


def took(started: datetime | None, finished: datetime | None) -> str:
    if not started or not finished:
        return ""
    seconds = max(0, int((finished - started).total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes} min {seconds} s" if minutes < 10 else f"{minutes} min"


def ebay_syncs(db: Session) -> list[EbaySync]:
    from app.ebay_models import EbaySyncRun

    rows = []
    for kind, label in EBAY_KINDS.items():
        last = db.scalar(select(EbaySyncRun).where(EbaySyncRun.kind == kind).order_by(EbaySyncRun.id.desc()).limit(1))
        ok = db.scalar(select(EbaySyncRun).where(EbaySyncRun.kind == kind, EbaySyncRun.status == "success")
                       .order_by(EbaySyncRun.id.desc()).limit(1))
        rows.append(EbaySync(kind, label, last.status if last else None, last.started_at if last else None,
                             took(last.started_at, last.finished_at) if last else "", last.records if last else None,
                             (last.error or "") if last else "", (ok.finished_at or ok.started_at) if ok else None))
    from app.support.ebay import messages

    missing = messages.permission_missing(db)
    for job, label in (("support_ebay", "Support: case checks"), ("support_messages", "Support: customer messages"),
                       ("support_notices", "Support: eBay notifications")):
        last, ok = _latest(db, job), _latest(db, job, success=True)
        off = ("Needs eBay's permission to read messages: Reconnect above and accept it on eBay's page"
               if job != "support_ebay" and missing and last is None else "")
        rows.append(EbaySync(job, label, last.status if last else None, last.started_at if last else None,
                             took(last.started_at, last.finished_at) if last else "", last.rows if last else None,
                             (last.error or "") if last else "", (ok.finished_at or ok.started_at) if ok else None, off=off))
    return rows


def last_run_at(row: JobRow) -> datetime | None:
    return row.last.started_at if row.last else None
