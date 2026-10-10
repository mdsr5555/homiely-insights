"""Make sure the "hr" schema and its tables exist (empty if new).

    python -m app.hr.schema

Used after a restore that leaves HR out (a dev refresh from production, or a backup without its
encrypted HR part): the main database dump never contains HR, so the schema is created empty.
Safe to run any time: it only creates what's missing.
"""
from sqlalchemy import text

from app.db import get_engine
from app.models import Base


def ensure() -> int:
    engine = get_engine()
    tables = [t for t in Base.metadata.sorted_tables if t.schema == "hr"]
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("CREATE SCHEMA IF NOT EXISTS hr"))
        Base.metadata.create_all(connection, tables=tables, checkfirst=True)
    return len(tables)


if __name__ == "__main__":
    print(f"HR schema ready ({ensure()} tables).")
