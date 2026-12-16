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


# ---------------------------------------------------------------- documents / jobs helpers


@pytest.fixture
def settings_override():
    """Temporarily change settings (the Settings object is cached process-wide)."""
    from app.config import get_settings

    s = get_settings()
    saved = {}

    def apply(**kw):
        for k, v in kw.items():
            saved.setdefault(k, getattr(s, k))
            setattr(s, k, v)

    yield apply
    for k, v in saved.items():
        setattr(s, k, v)


@pytest.fixture(autouse=True)
def _fast_retries():
    """Retries run immediately in tests unless a test overrides the backoff."""
    from app.config import get_settings

    s = get_settings()
    old = s.job_retry_base_seconds
    s.job_retry_base_seconds = 0
    yield
    s.job_retry_base_seconds = old


def make_pdf(text_lines=("Synthetic invoice",), pages=1) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for p in range(pages):
        page = doc.new_page()
        for i, line in enumerate(text_lines):
            page.insert_text((72, 72 + 18 * i), f"{line} (page {p + 1})")
    data = doc.tobytes()
    doc.close()
    return data


def make_image(fmt="PNG", size=(120, 80), color=(200, 30, 30)) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


# Same shape as the supplied damaged fixture: a valid PDF header followed by nothing usable.
CORRUPT_PDF = b"%PDF-1.4\nSynthetic truncated invoice for recovery testing.\n"


def upload(client, client_id, *files, simulate_failure=None):
    """files: (filename, bytes) tuples."""
    data = {"simulate_failure": simulate_failure} if simulate_failure else None
    return client.post(
        f"/api/clients/{client_id}/documents",
        files=[("files", (name, content, "application/octet-stream")) for name, content in files],
        data=data,
    )


def run_worker_until_idle(worker_id="test-worker", max_jobs=100) -> int:
    from app.jobs.runner import process_one

    n = 0
    while n < max_jobs and process_one(worker_id):
        n += 1
    return n


def db_scalar(sql, **params):
    from sqlalchemy import text

    from app.db import get_engine

    with get_engine().connect() as conn:
        return conn.execute(text(sql), params).scalar()


def db_all(sql, **params):
    from sqlalchemy import text

    from app.db import get_engine

    with get_engine().connect() as conn:
        return conn.execute(text(sql), params).all()


# ---------------------------------------------------------------- retrieval / cache world


def _first_id(r):
    assert r.status_code in (200, 201, 202), r.text
    return r.json()["results"][0]["document_id"]


@pytest.fixture
def world(demo_world, login_as):
    """Juniper: an invoice whose manufacturer has no GSTIN; Cedar: a 12-page agreement with a
    buried clause; Meridian: a similar invoice from another seller. Used by Phase 5/6 tests."""
    from tests import synthetic

    JUNIPER, MERIDIAN, CEDAR = "Juniper Transit", "Meridian Venue Works", "Cedar Fulfilment"
    asha, ravi = login_as("asha@ledgerline.demo"), login_as("ravi@ledgerline.demo")
    c = demo_world["clients"]
    ids = {
        "harbour": _first_id(upload(asha, c[JUNIPER], ("harbour.pdf", synthetic.party_block_invoice("Forge Makers Ltd")))),
        "agreement": _first_id(upload(asha, c[CEDAR], ("agreement.pdf", synthetic.logistics_agreement()))),
        # Meridian holds a similar invoice with a different seller and GSTIN
        "meridian": _first_id(upload(ravi, c[MERIDIAN], ("other.pdf", synthetic.party_block_invoice(
            "Forge Makers Ltd", seller="Quayside Fasteners", seller_gstin="27AAAAA0000A1Z5")))),
    }
    run_worker_until_idle()
    return {"c": c, "ids": ids, "asha": asha, "ravi": ravi}
