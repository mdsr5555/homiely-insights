"""Restoring backups and the HR tables (app/hr/schema.py, scripts/restore.sh), on real PostgreSQL:
a backup from before HR (production's v0.4.1), one that keeps the HR structure, and older ones.
Runs in GitHub's migrations job (HOMIELY_TEST_POSTGRES_URL), in a scratch database."""
import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.hr import schema
from app.models import User

pytestmark = pytest.mark.skipif(not os.environ.get("HOMIELY_TEST_POSTGRES_URL"), reason="isolated CI PostgreSQL only")


@pytest.fixture
def scratch(monkeypatch):
    base = make_url(os.environ["HOMIELY_TEST_POSTGRES_URL"])
    name = "hr_schema_" + uuid.uuid4().hex[:12]
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
    engine = create_engine(base.set(database=name))
    monkeypatch.setattr(schema, "get_engine", lambda: engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
    User.__table__.create(engine)  # HR records link to app users
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


def at(engine, version):
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM alembic_version"))
        connection.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": version})


def has_hr(engine):
    with engine.connect() as connection:
        return connection.execute(text("SELECT to_regclass('hr.employees')")).scalar() is not None


def test_backup_from_before_hr_leaves_it_to_the_upgrade(scratch):
    at(scratch, "0019")  # production's v0.4.1: 0037 must be able to create the HR tables
    assert "the upgrade creates the HR tables" in schema.before_upgrade(head="0042")
    assert not has_hr(scratch)


def test_backup_with_the_hr_structure_is_left_alone(scratch):
    at(scratch, "0042")
    schema.ensure()
    assert "restored with the backup" in schema.before_upgrade(head="0042")


def test_older_backup_without_the_structure(scratch):
    at(scratch, "0042")
    assert "created empty" in schema.before_upgrade(head="0042") and has_hr(scratch)
    with scratch.begin() as connection:
        connection.execute(text("DROP SCHEMA hr CASCADE"))
    at(scratch, "0040")
    with pytest.raises(schema.SchemaError, match="restore it with the code of version 0040"):
        schema.before_upgrade(head="0042")
    assert not has_hr(scratch)
