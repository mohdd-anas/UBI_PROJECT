import os
import sys
from pathlib import Path

import pytest

# Make `app` importable however pytest is invoked (whole suite or a single file, from any cwd).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

# Tests run against a real Postgres + pgvector (docker compose up -d db), in a DEDICATED
# database. DATABASE_URL is overwritten (not defaulted) so tests can never truncate a dev or
# hosted database that happens to be configured in the environment or .env.
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://practicedesk:practicedesk@localhost:5433/practicedesk_test"
)
if not TEST_DATABASE_URL.rsplit("/", 1)[-1].split("?")[0].endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL must point at a database whose name ends in _test")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["LLM_PROVIDER"] = "fake"


def _ensure_test_database() -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url = make_url(TEST_DATABASE_URL)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": url.database}).first():
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    from alembic import command
    from alembic.config import Config

    _ensure_test_database()
    backend = os.path.join(os.path.dirname(__file__), "..", "backend")
    cfg = Config(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    command.upgrade(cfg, "head")


# ---------------------------------------------------------------- tenancy helpers

TEST_PASSWORD = "correct-horse-battery"


@pytest.fixture
def clean_db():
    from sqlalchemy import text

    from app.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("TRUNCATE firms, users, invites, sessions RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def new_client():
    """Factory for API clients. Each has its own cookie jar = an independent browser session."""
    from fastapi.testclient import TestClient

    from app.main import app

    def make() -> TestClient:
        return TestClient(app, headers={"x-practicedesk-csrf": "1"})

    return make


@pytest.fixture
def login_as(new_client):
    def _login(email: str, password: str = TEST_PASSWORD):
        c = new_client()
        r = c.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return c

    return _login


@pytest.fixture
def demo_world(clean_db):
    """The real demo seed (two firms, clients, assignments). Returns name -> id lookups."""
    from sqlalchemy import text

    from app.db import get_engine
    from app.seed import seed

    with get_engine().begin() as conn:
        seed(conn, TEST_PASSWORD)
        clients = {r.name: str(r.id) for r in conn.execute(text("SELECT id, name FROM clients"))}
        firms = {r.name: str(r.id) for r in conn.execute(text("SELECT id, name FROM firms"))}
        users = {r.email: str(r.id) for r in conn.execute(text("SELECT id, email FROM users"))}
    return {"clients": clients, "firms": firms, "users": users}
