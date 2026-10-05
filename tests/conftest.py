import os
import tempfile

# Tests always use a throwaway SQLite file, never the real database, even inside
# the Docker containers where DATABASE_URL points at Postgres.
_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_db_file.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file.name}"
os.environ["SESSION_SECRET"] = "test-secret-" + "x" * 40
os.environ["ENABLED_MARKETPLACES"] = "UK"
# Uploads (the logo) go to a throwaway folder too, never the real volume.
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="homiely-test-uploads-")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import hash_password  # noqa: E402
from app.db import get_engine, session_scope  # noqa: E402
from app.models import Base, User  # noqa: E402

PASSWORD = "a-long-test-password"


@pytest.fixture(autouse=True)
def no_logo():
    """Every test starts without an uploaded logo."""
    from app.services.logo import remove_logo

    remove_logo()
    yield
    remove_logo()


@pytest.fixture
def db():
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with session_scope() as session:
        yield session


@pytest.fixture
def client(db):
    from app.main import app

    # https, because the session cookie is marked Secure.
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def logged_in(client, db):
    db.add(User(email="owner@example.com", password_hash=hash_password(PASSWORD)))
    db.commit()
    response = client.post(
        "/login", data={"email": "owner@example.com", "password": PASSWORD}, follow_redirects=False
    )
    assert response.status_code == 303
    return client
