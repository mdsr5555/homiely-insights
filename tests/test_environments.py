"""Dev / staging / production: the banner, email, Asana, the Amazon syncs, a refreshed copy."""
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.config import Settings, get_settings
from app.models import PurchaseOrder, User
from app.services.email import EmailError, redirect_if_needed
from scripts import backup_alert, sanitize_copy
from worker.main import add_jobs

from .conftest import make_user
from .test_orders import add_supplier, make_order
from .test_web import seed


@pytest.fixture
def as_env(monkeypatch):
    """Switch the running settings to another environment (and other settings) for one test."""
    settings = get_settings()

    def switch(app_env, **values):
        monkeypatch.setattr(settings, "app_env", app_env)
        for name, value in values.items():
            monkeypatch.setattr(settings, name, value)
        return settings

    return switch


def message(to="buyer@example.com", subject="Reset your password"):
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content("hello")
    return msg


def test_app_env_is_required_and_checked():
    for bad in ("", "production", "test"):
        with pytest.raises(ValidationError):
            Settings(database_url="sqlite://", app_env=bad)
    assert Settings(database_url="sqlite://", app_env=" Dev ").app_env == "dev"


def test_syncs_and_asana_default_to_production_only():
    base = dict(database_url="sqlite://", asana_pat="pat", asana_workspace_gid="1", asana_project_gid="2")
    prod, dev = Settings(app_env="prod", **base), Settings(app_env="dev", **base)
    assert prod.syncs_scheduled and prod.asana_configured
    assert not dev.syncs_scheduled and not dev.asana_configured
    sandbox = Settings(app_env="dev", sync_enabled=True, asana_enabled=True, ebay_sync_enabled=True, **base)
    assert sandbox.asana_configured
    assert not sandbox.syncs_scheduled and not sandbox.ebay_syncs_scheduled  # dev: manual syncs only, whatever the flags
    staging = Settings(app_env="staging", sync_enabled=True, ebay_sync_enabled=True, **base)
    assert staging.syncs_scheduled and staging.ebay_syncs_scheduled
    assert not Settings(app_env="prod", sync_enabled=False, asana_enabled=False, **base).asana_configured


def test_email_outside_production_only_goes_to_the_redirect_address(as_env, db):
    as_env("prod")
    assert redirect_if_needed(message())["To"] == "buyer@example.com"

    as_env("dev", mail_redirect_to="")
    with pytest.raises(EmailError, match="MAIL_REDIRECT_TO"):
        redirect_if_needed(message())

    as_env("dev", mail_redirect_to="tester@homiely.com")
    msg = redirect_if_needed(message())
    assert msg["To"] == "tester@homiely.com" and msg["X-Original-To"] == "buyer@example.com"
    assert msg["Subject"] == "[DEV] Reset your password (for buyer@example.com)"


def test_dev_without_a_redirect_shows_links_instead_of_emailing(as_env):
    settings = as_env("dev", smtp_host="smtp.example.com", smtp_from="app@example.com", mail_redirect_to="")
    assert not settings.smtp_configured
    as_env("dev", mail_redirect_to="tester@homiely.com")
    assert settings.smtp_configured
    as_env("prod", mail_redirect_to="")
    assert settings.smtp_configured


def test_mail_blocked_accounts_never_get_email_even_in_production(as_env, db):
    user = make_user(db, "real.person@example.com")
    user.mail_blocked = True
    db.commit()
    as_env("prod", mail_redirect_to="")
    with pytest.raises(EmailError):
        redirect_if_needed(message(to="Real.Person@example.com"))
    as_env("prod", mail_redirect_to="tester@homiely.com")
    assert redirect_if_needed(message(to="real.person@example.com"))["To"] == "tester@homiely.com"


def test_dev_banner_on_every_page(as_env, logged_in):
    assert 'id="env-banner"' not in logged_in.get("/").text
    as_env("dev", mail_redirect_to="tester@homiely.com")
    for page in ("/", "/stock", "/login"):
        html = logged_in.get(page).text
        assert 'id="env-banner"' in html and "DEV" in html and "tester@homiely.com" in html, page
        assert "<title>[DEV] " in html, page
    assert "Scheduled syncs are off in this copy" in logged_in.get("/accounts/amazon").text


class FakeScheduler:
    def __init__(self):
        self.ids = []

    def add_job(self, func, trigger, **kwargs):
        self.ids.append(kwargs["id"])


def test_scheduled_amazon_syncs_only_where_switched_on(as_env):
    from datetime import datetime

    now = datetime(2026, 10, 7, 9)
    # Dev never schedules syncs, even with SYNC_ENABLED (it shares production's keysets: manual only).
    for env, enabled, expected in [("prod", None, 10), ("dev", None, 0), ("dev", True, 0), ("staging", True, 10),
                                   ("staging", None, 0), ("prod", False, 0)]:
        scheduler = FakeScheduler()
        add_jobs(scheduler, as_env(env, sync_enabled=enabled), now)
        assert len(scheduler.ids) == expected, (env, enabled)


def test_a_refreshed_copy_is_made_safe(as_env, db):
    make_user(db, "owner@example.com", role="super_admin")
    make_user(db, "buyer@example.com")
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 10)
    order.asana_task_gid, order.asana_task_url, order.asana_pending = "123", "https://app.asana.com/0/1/123", "[]"
    db.commit()

    as_env("prod")
    with pytest.raises(SystemExit, match="production"):
        sanitize_copy.sanitize()

    as_env("dev")
    assert "2 account(s) mail-blocked; 1 order(s) unlinked" in sanitize_copy.sanitize()
    db.expire_all()
    assert all(u.mail_blocked for u in db.scalars(select(User)))
    order = db.get(PurchaseOrder, order.id)
    assert order.asana_task_gid is None and order.asana_task_url is None and order.asana_pending is None


def test_backup_alerts_go_to_the_super_admins(as_env, db, monkeypatch):
    make_user(db, "owner@example.com", role="super_admin")
    make_user(db, "admin@example.com", role="admin")
    sent = []
    monkeypatch.setattr(backup_alert, "smtp_configured", lambda: True)
    monkeypatch.setattr(backup_alert, "send_email", lambda to, subject, template, ctx: sent.append((to, subject, ctx["problem"])))
    assert backup_alert.alert("prod", "pg_dump failed") == "Emailed 1."
    assert sent == [("owner@example.com", "Homiely Insights: prod backup problem", "pg_dump failed")]

    # No database to ask: ALERT_EMAILS instead.
    monkeypatch.setattr(backup_alert, "session_scope", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    as_env("prod", alert_emails="a@example.com, b@example.com")
    assert backup_alert.recipients() == ["a@example.com", "b@example.com"]


def test_production_sync_schedule(as_env):
    """Amazon sales every 3 hours; eBay three times a day (listings once a day)."""
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    from worker import main as worker_main

    scheduler = BackgroundScheduler(timezone="Europe/London")
    worker_main.add_jobs(scheduler, as_env("prod", sync_enabled=True), datetime.now(UTC))
    sales = scheduler.get_job("sync_sales").trigger
    assert isinstance(sales, CronTrigger)
    start = datetime(2026, 10, 12, 0, 0, tzinfo=ZoneInfo("Europe/London"))
    fires, now = [], start
    for _ in range(9):
        now = sales.get_next_fire_time(None, now + timedelta(seconds=1) if fires else now)
        fires.append(now.hour)
    assert fires == [0, 3, 6, 9, 12, 15, 18, 21, 0]
    assert worker_main.EBAY_HOURS == "6,14,22"
