"""Database engine and session factory."""
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


SCHEMAS = ("hr", "support")  # besides the main one


@lru_cache
def get_engine() -> Engine:
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        _attach_schemas(engine)
    return engine


def _attach_schemas(engine: Engine) -> None:
    """SQLite (tests) has no schemas: each one (hr, the HR module's; support, the Support
    module's) is an attached database file next to the main one, so the same models work on
    SQLite and PostgreSQL."""
    from sqlalchemy import event

    database = engine.url.database or ""
    files = {schema: ":memory:" if database in ("", ":memory:") else f"{database}.{schema}" for schema in SCHEMAS}

    @event.listens_for(engine, "connect")
    def _attach(dbapi_connection, _record):
        for schema, file in files.items():
            dbapi_connection.execute(f"ATTACH DATABASE '{file}' AS {schema}")


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """A session that commits on success and rolls back on error."""
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with session_scope() as session:
        yield session
