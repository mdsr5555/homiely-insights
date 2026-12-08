"""scripts/migration_check.py (moving to a new server), on real PostgreSQL: the same data gives
the same fingerprints, any change to a row or a file changes them, and the key check opens the
HR and eBay data with the right keys only. Runs in GitHub's migrations job
(HOMIELY_TEST_POSTGRES_URL), in a scratch database."""
import os
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet, MultiFernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

import app.amazon_finance_models  # noqa: F401  (every table in the metadata)
import app.ebay_models  # noqa: F401
from app.config import get_settings
from app.ebay_models import EbayAccount
from app.hr import crypto
from app.hr import files as hr_files
from app.hr.models import Employee
from app.models import Base, Supplier
from app.services import ebay
from scripts import migration_check

pytestmark = pytest.mark.skipif(not os.environ.get("HOMIELY_TEST_POSTGRES_URL"), reason="isolated CI PostgreSQL only")


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    base = make_url(os.environ["HOMIELY_TEST_POSTGRES_URL"])
    name = "migration_" + uuid.uuid4().hex[:12]
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
    engine = create_engine(base.set(database=name))
    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA hr"))
        connection.execute(text("CREATE SCHEMA support"))
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('0069')"))
        Base.metadata.create_all(connection)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def scope():
        session = factory()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    monkeypatch.setattr(migration_check, "session_scope", scope)
    key = Fernet(Fernet.generate_key())
    monkeypatch.setattr(ebay, "cipher", lambda: key)
    uploads = tmp_path / "uploads"
    (uploads / "attachments").mkdir(parents=True)
    (uploads / "attachments" / "invoice.pdf").write_bytes(b"%PDF-1.4 invoice")
    monkeypatch.setattr(get_settings(), "upload_dir", str(uploads))
    yield scope, uploads
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


def run(capsys, *argv):
    code = migration_check.main(list(argv))
    return code, capsys.readouterr().out


def fingerprints(out):
    return [line.split("fingerprint ")[1] for line in out.splitlines() if "fingerprint " in line]


def test_the_same_data_gives_the_same_fingerprints_and_any_change_shows(scratch, capsys, tmp_path):
    scope, uploads = scratch
    with scope() as db:
        db.add(Supplier(type="goods", name="Ningbo Textiles"))
    code, first = run(capsys, "fingerprint", "--detail", str(tmp_path / "old.txt"))
    assert code == 0 and "Database version: 0069" in first
    assert re.search(r"Suppliers:\s+1\n", first)
    assert "Files:    1 files" in first
    assert run(capsys, "fingerprint")[1] == first.replace(f"Per table: {tmp_path / 'old.txt'}\n", "")

    with scope() as db:  # one value in one row
        db.execute(text("UPDATE suppliers SET name = 'Ningbo Textile'"))
    changed = run(capsys, "fingerprint", "--detail", str(tmp_path / "new.txt"))[1]
    assert fingerprints(changed)[0] != fingerprints(first)[0]
    assert fingerprints(changed)[1] == fingerprints(first)[1]
    old, new = (tmp_path / "old.txt").read_text().splitlines(), (tmp_path / "new.txt").read_text().splitlines()
    assert [line.split()[0] for line in set(old) ^ set(new)] == ["public.suppliers"] * 2

    (uploads / "attachments" / "invoice.pdf").write_bytes(b"%PDF-1.4 invoice!")  # one file
    assert fingerprints(run(capsys, "fingerprint")[1])[1] != fingerprints(first)[1]


def test_busy_says_whether_a_sync_is_running(scratch, capsys):
    scope, _ = scratch
    assert run(capsys, "busy") == (0, "No sync running or queued.\n")
    with scope() as db:
        db.execute(text("INSERT INTO sync_runs (job, status, started_at) VALUES ('sync_sales', 'running', now())"))
    code, out = run(capsys, "busy")
    assert code == 1 and out.startswith("Wait: ")


def test_rows_in_another_order_give_the_same_fingerprint(scratch, capsys):
    scope, _ = scratch
    with scope() as db:
        db.add_all([Supplier(type="goods", name="A"), Supplier(type="goods", name="B")])
    first = run(capsys, "fingerprint")[1]
    with scope() as db:  # the same rows, physically rewritten in another order
        db.execute(text("CREATE TEMP TABLE s AS SELECT * FROM suppliers ORDER BY id DESC"))
        db.execute(text("DELETE FROM suppliers"))
        db.execute(text("INSERT INTO suppliers SELECT * FROM s"))
    assert run(capsys, "fingerprint")[1] == first


def test_the_keys_open_hr_and_ebay_data_and_a_wrong_key_is_reported(scratch, capsys, monkeypatch):
    scope, _ = scratch
    with scope() as db:
        db.add(Employee(employee_number="EMP-0001", first_name="Sam", last_name="Lee",
                        ni_number="QQ123456C", sort_code="112233", account_number="12345678"))
        db.add(EbayAccount(seller_id="seller", tokens=ebay.seal({"refresh_token": "r"}), scopes="",
                           token_expires=datetime(2027, 1, 1, tzinfo=UTC)))
    name = hr_files.store(b"contract", "pdf")
    try:
        code, out = run(capsys, "keys")
        assert code == 0, out
        assert "HR: 1 employee(s), 3 encrypted value(s)" in out
        assert "HR files: 1 open" in out and "eBay: 1 of 1 eBay sign-in(s)" in out
        assert "Keys ok." in out and "QQ123456C" not in out and "contract" not in out

        other = MultiFernet([Fernet(Fernet.generate_key())])
        monkeypatch.setattr(crypto, "_fernet", lambda: other)
        monkeypatch.setattr(ebay, "cipher", lambda: Fernet(Fernet.generate_key()))
        code, out = run(capsys, "keys")
        assert code == 1
        assert "PROBLEM: HR values" in out and f"PROBLEM: HR file {name}" in out
        assert "PROBLEM: ebay_accounts row" in out and "QQ123456C" not in out
    finally:
        hr_files.remove(name)
