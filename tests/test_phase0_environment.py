"""Phase 0: the runtime dependencies actually work (not just import)."""

from fastapi.testclient import TestClient
from sqlalchemy import text

from app import diagnostics
from app.db import get_engine
from app.main import app

client = TestClient(app)


def test_liveness():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_unknown_api_route_is_404_not_spa():
    assert client.get("/api/does-not-exist").status_code == 404


def test_database_and_pgvector():
    r = diagnostics.check_database()
    assert r["pgvector"]
    assert abs(r["cosine_distance_probe"] - 1.0) < 1e-6  # orthogonal vectors


def test_pymupdf_text_layer():
    assert diagnostics.PROBE_TEXT in diagnostics.check_pymupdf()["text_layer"]


def test_tesseract_ocr():
    assert "Practice Desk" in diagnostics.check_tesseract()["ocr_text"]


def test_fastembed_dimensions():
    assert diagnostics.check_fastembed()["dimensions"] == 384


def test_worker_check_reports_stale_and_fresh_heartbeat():
    with get_engine().begin() as conn:
        conn.execute(text("DELETE FROM worker_heartbeats"))
    assert diagnostics._timed(diagnostics.check_worker)["ok"] is False
    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO worker_heartbeats (worker_id) VALUES ('test-worker')"))
    assert diagnostics._timed(diagnostics.check_worker)["ok"] is True


def test_deep_health_endpoint_reports_every_check():
    body = client.get("/api/health/deep").json()
    assert set(body["checks"]) == {"database", "pymupdf", "tesseract", "fastembed", "worker"}
