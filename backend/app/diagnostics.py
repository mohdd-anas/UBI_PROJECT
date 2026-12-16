"""Phase 0 environment checks.

Each check exercises a real dependency end to end (not just an import), so a
green result means the deployment environment can actually do the work:
  database  - connect, pgvector extension present, vector distance query runs
  pymupdf   - build a PDF in memory and read its text layer back
  tesseract - OCR an image rendered by PyMuPDF
  fastembed - embed a sentence with the configured local ONNX model
  worker    - a worker process has written a recent heartbeat
"""

import io
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine

PROBE_TEXT = "Practice Desk OCR probe 2026"


def _timed(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        result = {"ok": True, **fn()}
    except Exception as exc:  # report any failure as data, never crash the endpoint
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]}
    result["ms"] = round((time.perf_counter() - start) * 1000, 1)
    return result


def check_database() -> dict[str, Any]:
    with get_engine().connect() as conn:
        version = conn.execute(text("SHOW server_version")).scalar_one()
        ext = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
        if ext is None:
            raise RuntimeError("pgvector extension is not installed (run migrations)")
        dist = conn.execute(text("SELECT '[1,0,0]'::vector <=> '[0,1,0]'::vector")).scalar_one()
    return {"server_version": version, "pgvector": ext, "cosine_distance_probe": float(dist)}


def _probe_pdf_bytes() -> bytes:
    import pymupdf as fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=200)
    page.insert_text((40, 100), PROBE_TEXT, fontsize=24)
    data = doc.tobytes()
    doc.close()
    return data


def check_pymupdf() -> dict[str, Any]:
    import pymupdf as fitz

    with fitz.open(stream=_probe_pdf_bytes(), filetype="pdf") as doc:
        extracted = doc[0].get_text().strip()
    if PROBE_TEXT not in extracted:
        raise RuntimeError(f"unexpected text layer: {extracted!r}")
    return {"version": fitz.__version__, "text_layer": extracted}


def check_tesseract() -> dict[str, Any]:
    import pymupdf as fitz
    import pytesseract
    from PIL import Image

    with fitz.open(stream=_probe_pdf_bytes(), filetype="pdf") as doc:
        png = doc[0].get_pixmap(dpi=200).tobytes("png")
    ocr = pytesseract.image_to_string(Image.open(io.BytesIO(png))).strip()
    if "Practice Desk" not in ocr:
        raise RuntimeError(f"OCR did not recover probe text: {ocr!r}")
    return {"version": str(pytesseract.get_tesseract_version()), "ocr_text": ocr}


def check_fastembed() -> dict[str, Any]:
    from fastembed import TextEmbedding

    settings = get_settings()
    model = TextEmbedding(model_name=settings.embed_model, cache_dir=settings.embed_cache_dir)
    vec = next(iter(model.embed(["claim deadline for a delayed temperature-controlled shipment"])))
    return {"model": settings.embed_model, "dimensions": int(len(vec))}


def check_worker() -> dict[str, Any]:
    stale_after = get_settings().worker_stale_after_seconds
    with get_engine().connect() as conn:
        row = conn.execute(
            text(
                "SELECT worker_id, EXTRACT(EPOCH FROM (now() - last_seen_at)) AS age "
                "FROM worker_heartbeats ORDER BY last_seen_at DESC LIMIT 1"
            )
        ).first()
    if row is None:
        raise RuntimeError("no worker heartbeat recorded")
    age = float(row.age)
    if age > stale_after:
        raise RuntimeError(f"latest worker heartbeat is {age:.0f}s old (> {stale_after:.0f}s)")
    return {"worker_id": row.worker_id, "heartbeat_age_s": round(age, 1)}


CHECKS: dict[str, Callable[[], dict[str, Any]]] = {
    "database": check_database,
    "pymupdf": check_pymupdf,
    "tesseract": check_tesseract,
    "fastembed": check_fastembed,
    "worker": check_worker,
}


def run_all() -> dict[str, Any]:
    results = {name: _timed(fn) for name, fn in CHECKS.items()}
    return {"ok": all(r["ok"] for r in results.values()), "checks": results}
