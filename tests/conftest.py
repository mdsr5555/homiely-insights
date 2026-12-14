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
# Never the server's own keys and switches (the tests also run inside dev's containers, whose .env
# has real ones): each test that needs one sets it.
for _name in ("EBAY_DELETION_TOKEN", "ANTHROPIC_API_KEY", "AMAZON_ADS_CLIENT_ID", "AMAZON_ADS_CLIENT_SECRET",
              "AMAZON_ADS_TOKEN_KEY", "APP_DOMAIN", "EXPENSES_SMTP_HOST", "EXPENSES_SMTP_PORT", "EXPENSES_SMTP_USER",
              "EXPENSES_SMTP_PASSWORD", "EXPENSES_SMTP_FROM"):
    os.environ.pop(_name, None)
os.environ["SUPPORT_ALLOW_WRITES"] = "false"
os.environ["SUPPORT_EBAY_SCHEDULED"] = "false"
os.environ["SUPPORT_AI_MODEL"] = "claude-opus-5-5"
os.environ["SUPPORT_AI_EFFORT"] = "medium"
os.environ["SUPPORT_AI_MONTHLY_BUDGET_USD"] = "20"
os.environ["SUPPORT_CHECK_HOURS"] = "8-20/2"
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
    # scripts/test.sh: a live progress bar instead of dots (tests/progress.py). With parallel
    # workers (pytest -n, pytest-xdist) only the main process draws it.
    if os.environ.get("TEST_PROGRESS") == "1" and not hasattr(config, "workerinput"):
        from tests.progress import Progress, XdistTotal

        progress = Progress(config)
        config.pluginmanager.register(progress, "homiely-progress")
        if config.pluginmanager.hasplugin("xdist"):
            config.pluginmanager.register(XdistTotal(progress), "homiely-progress-xdist")


def shard(items, part: int, parts: int) -> list:
    """The tests of part `part` (1..parts) of the suite: whole files, the biggest first, each
    to the part with the fewest tests so far, so the parts are about the same size. The same on
    every machine (collection is), so the parts never overlap or miss a test."""
    files: dict[str, list] = {}
    for item in items:
        files.setdefault(item.nodeid.split("::")[0], []).append(item)
    sizes = [0] * parts
    mine: list = []
    for name in sorted(files, key=lambda f: (-len(files[f]), f)):
        target = min(range(parts), key=lambda i: (sizes[i], i))
        sizes[target] += len(files[name])
        if target == part - 1:
            mine += files[name]
    return mine


PER_PART = 200  # CI: about this many tests a part at most


def pytest_collection_modifyitems(config, items):
    # CI runs the suite in parts on separate machines: TEST_SHARD=2/4 runs the second quarter.
    wanted = os.environ.get("TEST_SHARD", "")
    if not wanted:
        return
    part, parts = (int(n) for n in wanted.split("/"))
    if part == 1 and len(items) > PER_PART * parts:  # once per run, on GitHub's summary
        print(f"\n::warning::{len(items)} tests in {parts} parts is over {PER_PART} a part: "
              f"add a part in .github/workflows/ci.yml (matrix.part and TEST_SHARD)")
    keep = set(map(id, shard(items, part, parts)))
    config.hook.pytest_deselected(items=[i for i in items if id(i) not in keep])
    items[:] = [i for i in items if id(i) in keep]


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
    def fake_send(message, sender="main"):
        message.test_sender = sender  # which mailbox it would go through
        sent.append(message)

    monkeypatch.setattr(email, "send", fake_send)
    return sent
