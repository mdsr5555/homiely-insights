"""The "hr" schema around a restore (scripts/restore.sh), before the database is upgraded.

    python -m app.hr.schema --before-upgrade

Backups keep the HR tables' structure in the main dump (empty: the HR data is only in the
encrypted hr.dump.enc, the whole "hr" schema, which replaces those empty tables when HR is
restored), so a restored database normally has its HR tables, at the backup's own version, and
the upgrade changes them like everything else. Older cases:

- a database from before HR existed (version below 0037, e.g. production's v0.4.1 backups):
  nothing to do here, migration 0037 creates the HR tables during the upgrade;
- a backup made before the structure was kept (dev, 9-11 October 2026) that's already at this
  code's newest version: the empty HR tables are created here;
- such a backup at an older version: refused, because today's table shapes wouldn't match the
  migrations still to run. Restore it with that version's code, or use a newer backup.
"""
import sys

from sqlalchemy import text

from app.db import get_engine
from app.models import Base

HR_INTRODUCED = "0037"


class SchemaError(RuntimeError):
    pass


def ensure() -> int:
    """Create the "hr" schema and any missing HR tables (today's shapes)."""
    engine = get_engine()
    tables = [t for t in Base.metadata.sorted_tables if t.schema == "hr"]
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("CREATE SCHEMA IF NOT EXISTS hr"))
        Base.metadata.create_all(connection, tables=tables, checkfirst=True)
    return len(tables)


def code_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()


def before_upgrade(head: str | None = None) -> str:
    """What to do about HR before `alembic upgrade head` on a restored database."""
    with get_engine().connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
        has_hr = connection.execute(text("SELECT to_regclass('hr.employees')")).scalar() is not None
    if has_hr:
        return f"HR tables restored with the backup (version {version})."
    if version is None or version < HR_INTRODUCED:
        return f"Backup from before HR (version {version}): the upgrade creates the HR tables."
    head = head or code_head()
    if version == head:
        return f"HR schema created empty ({ensure()} tables, version {version})."
    raise SchemaError(f"This backup (version {version}) was made before backups kept the HR tables' structure, and "
                      f"this code is at {head}: restore it with the code of version {version}, or use a newer backup.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--before-upgrade"]:
        try:
            print(before_upgrade())
        except SchemaError as exc:
            sys.exit(str(exc))
    else:
        print(f"HR schema ready ({ensure()} tables).")
