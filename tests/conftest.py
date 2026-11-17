import os
import tempfile

# Tests always use a throwaway SQLite file, never the real database, even inside
# the Docker containers where DATABASE_URL points at Postgres.
_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_db_file.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file.name}"
os.environ["SESSION_SECRET"] = "test-secret-" + "x" * 40
os.environ["ENABLED_MARKETPLACES"] = "UK"
# Listings and sales: UK unless a test switches France on (tests/test_amazon_fr.py).
os.environ["SALES_MARKETPLACES"] = "UK"
# The tests assume the default stock-status thresholds, whatever the server's .env says.
os.environ["LEAD_TIME_DAYS"] = "60"
os.environ["TARGET_COVER_DAYS"] = "90"
# Uploads (the logo) go to a throwaway folder too, never the real volume.
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="homiely-test-uploads-")
# Never send real email from tests, even on a server whose .env has SMTP set up.
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_FROM"] = ""
os.environ["APP_BASE_URL"] = "https://inventory.example.com"
# Never call the real Asana from tests (tests that need it mock the API).
os.environ["ASANA_PAT"] = ""
os.environ["ASANA_WORKSPACE_GID"] = ""
os.environ["ASANA_PROJECT_GID"] = ""
# Server test commands must not consume a real eBay keyset from .env either.
for _ebay_key in ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "EBAY_RUNAME", "EBAY_REDIRECT_URI", "EBAY_TOKEN_KEY"):
    os.environ[_ebay_key] = ""
os.environ["EBAY_ENVIRONMENT"] = "sandbox"
os.environ["EBAY_SYNC_ENABLED"] = "false"
# Tests behave like production (the dev / staging differences have their own tests), with
# no email redirect and their own empty backups folder.
os.environ["APP_ENV"] = "prod"
os.environ["MAIL_REDIRECT_TO"] = ""
os.environ["ALERT_EMAILS"] = ""
os.environ["SYNC_ENABLED"] = ""
os.environ["ASANA_ENABLED"] = ""
# HR Management: a test-only encryption key and a throwaway folder for HR files.
os.environ["HR_ENCRYPTION_KEY"] = "q8cR2N3ZJkzYb7t4fJ0P1x0xG4uVb6S5r2cE1rT0yHs="
os.environ["HR_ENCRYPTION_OLD_KEYS"] = ""
os.environ["HR_UPLOAD_DIR"] = tempfile.mkdtemp(prefix="homiely-test-hr-")
os.environ["BACKUP_DIR"] = tempfile.mkdtemp(prefix="homiely-test-backups-")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import hash_password  # noqa: E402
from app.db import get_engine, session_scope  # noqa: E402
from app.models import Base, User  # noqa: E402

PASSWORD = "a-long-test-password"


def pytest_configure(config):
    # scripts/test.sh: a live progress bar instead of dots (tests/progress.py).
    if os.environ.get("TEST_PROGRESS") == "1":
        from tests.progress import Progress

        config.pluginmanager.register(Progress(config), "homiely-progress")


@pytest.fixture(autouse=True)
def no_logo():
    """Every test starts without an uploaded logo."""
    from app.services.logo import remove_logo

    remove_logo()
    yield
    remove_logo()


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    from app.services import ratelimit

    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


@pytest.fixture
def db():
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.services import permissions
    permissions.invalidate()  # each test starts from the default role permissions
    with session_scope() as session:
        yield session


def new_client():
    from app.main import app

    # https, because the session cookie is marked Secure.
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def client(db):
    return new_client()


def make_user(db, email, role="inventory_manager", name=None, password=PASSWORD):
    user = User(email=email, name=name, role=role, password_hash=hash_password(password) if password else None)
    db.add(user)
    db.commit()
    return user


def log_in(client, email, password=PASSWORD):
    response = client.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return client


@pytest.fixture
def logged_in(client, db):
    """Logged in as a super admin (can do everything)."""
    make_user(db, "owner@example.com", role="super_admin", name="Olivia Owner")
    return log_in(client, "owner@example.com")


@pytest.fixture
def as_admin(db):
    make_user(db, "admin@example.com", role="admin", name="Adam Admin")
    return log_in(new_client(), "admin@example.com")


@pytest.fixture
def as_manager(db):
    make_user(db, "manager@example.com", role="inventory_manager", name="Mia Manager")
    return log_in(new_client(), "manager@example.com")


@pytest.fixture
def storage_on(monkeypatch):
    """STORAGE_AUTOMATION on (off by default until Storage is redesigned): receipts change Storage."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_automation", True)


@pytest.fixture
def mailbox(monkeypatch):
    """Pretend SMTP is set up and collect the emails 'sent'."""
    from app.config import get_settings
    from app.services import email

    sent = []
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.com")
    monkeypatch.setattr(get_settings(), "smtp_from", "Homiely <no-reply@example.com>")
    monkeypatch.setattr(email, "send", sent.append)
    return sent
