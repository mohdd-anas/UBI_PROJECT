"""Pipeline stages.

Each stage has two halves:
  load(conn, doc) -> inputs           optional, short read of earlier stages' output
                                      (e.g. structure reads the stored page layouts)
  compute(doc, data, ctx) -> result   pure work, NO database access (may be slow: OCR, models);
                                      ctx.heartbeat() renews the job lease during long work,
                                      ctx.inputs is what load() returned
  write(conn, doc, result)         persists the result; runs inside the runner's transaction

write() must be idempotent: it REPLACES everything the stage owns for this document
(delete-then-insert by document_id), so re-running a stage after a crash or retry
never duplicates rows.

Public processing phases (documents.current_stage -> phase shown to users):
    inspect, extract -> EXTRACTING     structure -> STRUCTURING     index -> INDEXING
and only the runner's final publish step sets READY, after EVERY stage (including
index) has succeeded.

TEMPORARY (development only): stages with implemented=False are placeholders that
do nothing yet (after Phase 4: index only). While any placeholder remains, READY means "the pipeline ran to the
end", NOT "searchable": PIPELINE_SEARCHABLE is False and the API reports
searchable=false for every document. Search (Phase 5) must filter
documents.status = 'READY' and relies on index being real by then.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, Row, text

from app.config import get_settings
from app.jobs.errors import PermanentError


def _no_heartbeat() -> None:
    return None


@dataclass
class StageContext:
    heartbeat: Callable[[], None] = field(default=_no_heartbeat)
    inputs: Any = None


@dataclass(frozen=True)
class Stage:
    name: str
    phase: str  # public label while running: EXTRACTING | STRUCTURING | INDEXING
    failure_kind: str  # reported as documents.failed_stage: EXTRACTION or INDEXING
    compute: Callable[[Row, bytes, StageContext], Any]
    write: Callable[[Connection, Row, Any], None]
    implemented: bool = True
    load: Callable[[Connection, Row], Any] | None = None


# ------------------------------------------------------------------ inspect (real)


@dataclass(frozen=True)
class PageInfo:
    page_no: int
    width: float
    height: float
    text_layer_chars: int


def inspect_compute(doc: Row, data: bytes, ctx: StageContext | None = None) -> list[PageInfo]:
    """Open the file for real and record page geometry. Rejects corrupt, encrypted,
    empty or oversized files with a PermanentError (a retry cannot fix the bytes)."""
    settings = get_settings()
    if doc.content_type == "application/pdf":
        import pymupdf

        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise PermanentError("UNREADABLE_FILE", f"PDF could not be opened: {exc}") from exc
        with pdf:
            if pdf.needs_pass:
                raise PermanentError("ENCRYPTED_PDF", "PDF is password-protected")
            if pdf.page_count == 0:
                raise PermanentError("EMPTY_DOCUMENT", "PDF has no pages")
            if pdf.page_count > settings.max_pdf_pages:
                raise PermanentError(
                    "TOO_MANY_PAGES", f"PDF has {pdf.page_count} pages (limit {settings.max_pdf_pages})"
                )
            pages = []
            for i, page in enumerate(pdf, start=1):
                try:
                    chars = len(page.get_text().strip())
                except Exception as exc:
                    raise PermanentError("UNREADABLE_FILE", f"page {i} could not be read: {exc}") from exc
                pages.append(PageInfo(i, page.rect.width, page.rect.height, chars))
            return pages

    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if width * height > settings.max_image_pixels:
                raise PermanentError(
                    "IMAGE_TOO_LARGE", f"image is {width}x{height} (limit {settings.max_image_pixels} pixels)"
                )
            img.load()  # fully decode: catches truncated/corrupt image data
    except PermanentError:
        raise
    except Image.DecompressionBombError as exc:
        raise PermanentError("IMAGE_TOO_LARGE", str(exc)) from exc
    except Exception as exc:
        raise PermanentError("UNREADABLE_FILE", f"image could not be decoded: {exc}") from exc
    return [PageInfo(1, float(width), float(height), 0)]


def inspect_write(conn: Connection, doc: Row, pages: list[PageInfo]) -> None:
    conn.execute(text("DELETE FROM document_pages WHERE document_id = :d"), {"d": doc.id})
    conn.execute(
        text(
            "INSERT INTO document_pages (firm_id, client_id, document_id, page_no, width, height, text_layer_chars) "
            "VALUES (:f, :c, :d, :p, :w, :h, :t)"
        ),
        [
            {"f": doc.firm_id, "c": doc.client_id, "d": doc.id, "p": p.page_no, "w": p.width, "h": p.height,
             "t": p.text_layer_chars}
            for p in pages
        ],
    )
    conn.execute(
        text("UPDATE documents SET page_count = :n, updated_at = now() WHERE id = :d"),
        {"n": len(pages), "d": doc.id},
    )


# ------------------------------------------------------------------ extract (real, Phase 3)


def extract_compute(doc: Row, data: bytes, ctx: StageContext | None = None):
    """Page-by-page transcription + layout/evidence (app.extraction). OCR can take seconds
    per page, so the lease is renewed between pages. Vision is optional: without it,
    uncertain regions are flagged and the document still completes."""
    from app.extraction.pipeline import extract_document
    from app.llm.vision import get_vision_provider

    ctx = ctx or StageContext()
    try:
        return extract_document(doc.content_type, data, vision=get_vision_provider(), heartbeat=ctx.heartbeat)
    except PermanentError:
        raise
    except Exception as exc:
        from app.jobs.errors import LeaseLost, TransientError

        if isinstance(exc, LeaseLost):
            raise
        # OCR engine / rendering problems may be environmental: bounded retries, then FAILED (EXTRACTION).
        raise TransientError("EXTRACTION_ERROR", f"{type(exc).__name__}: {exc}") from exc


def extract_write(conn: Connection, doc: Row, result) -> None:
    """Idempotent: overwrites the extraction columns of each page row (rows created by inspect)."""
    import json

    from app.extraction.pipeline import EXTRACTOR_VERSION
    from app.jobs.errors import TransientError

    for p in result.pages:
        updated = conn.execute(
            text(
                """
                UPDATE document_pages SET
                    width = :w, height = :h, rotation_applied = :rot, method = :m, transcription = :t,
                    layout = CAST(:layout AS JSONB), ocr_confidence = :conf, flagged_regions = :nf,
                    warnings = CAST(:warn AS JSONB), extractor_version = :v, extract_ms = :ms, extracted_at = now()
                WHERE document_id = :d AND page_no = :p AND firm_id = :f AND client_id = :c
                """
            ),
            {
                "w": p.width, "h": p.height, "rot": p.rotation_applied, "m": p.method, "t": p.transcription,
                "layout": json.dumps({**p.layout_json(), "quality": p.quality}),
                "conf": p.ocr_confidence, "nf": len(p.flags),
                "warn": json.dumps([w.__dict__ for w in p.warnings]), "v": EXTRACTOR_VERSION, "ms": p.extract_ms,
                "d": doc.id, "p": p.page_no, "f": doc.firm_id, "c": doc.client_id,
            },
        ).rowcount
        if updated != 1:
            raise TransientError("PAGE_ROW_MISSING", f"page {p.page_no} has no inspected row")
    conn.execute(
        text("UPDATE documents SET extraction_summary = CAST(:s AS JSONB), updated_at = now() WHERE id = :d"),
        {"s": json.dumps(result.summary), "d": doc.id},
    )


# ------------------------------------------------------------------ structure (real, Phase 4)


def structure_load(conn: Connection, doc: Row) -> list[dict]:
    rows = conn.execute(
        text(
            "SELECT page_no, method, width, height, layout FROM document_pages "
            "WHERE document_id = :d AND firm_id = :f AND client_id = :c ORDER BY page_no"
        ),
        {"d": doc.id, "f": doc.firm_id, "c": doc.client_id},
    ).mappings().all()
    return [dict(r) for r in rows]


def structure_compute(doc: Row, data: bytes, ctx: StageContext | None = None):
    """Document type, fields, parties, line items, totals and reconciliation from the stored
    page layouts (app.structuring). Pure computation over Phase 3 output: no OCR, no DB.
    Ambiguity is NOT an error: it becomes statuses and warnings and the document continues."""
    import time

    from app.jobs.errors import LeaseLost, TransientError
    from app.llm.fields import get_field_provider
    from app.structuring.structure import structure_document

    pages = (ctx.inputs if ctx else None) or []
    if not pages or any(p["layout"] is None for p in pages):
        raise TransientError("EXTRACTION_MISSING", "page layouts are missing; extraction must run first")
    started = time.perf_counter()
    try:
        result = structure_document(pages, get_field_provider())
    except LeaseLost:
        raise
    except Exception as exc:  # a bug or bad data: bounded retries, then FAILED (EXTRACTION)
        raise TransientError("STRUCTURING_ERROR", f"{type(exc).__name__}: {exc}") from exc
    return result, int((time.perf_counter() - started) * 1000)


def structure_write(conn: Connection, doc: Row, computed) -> None:
    from app.structuring.store import replace_structure

    result, ms = computed
    replace_structure(conn, doc, result, ms)


# ------------------------------------------------------------------ placeholders


def _not_yet_implemented_compute(doc: Row, data: bytes, ctx: StageContext | None = None) -> None:
    return None


def _not_yet_implemented_write(conn: Connection, doc: Row, result: None) -> None:
    return None


STAGES: list[Stage] = [
    Stage("inspect", "EXTRACTING", "EXTRACTION", inspect_compute, inspect_write),
    Stage("extract", "EXTRACTING", "EXTRACTION", extract_compute, extract_write),
    Stage("structure", "STRUCTURING", "EXTRACTION", structure_compute, structure_write, load=structure_load),
    Stage("index", "INDEXING", "INDEXING", _not_yet_implemented_compute, _not_yet_implemented_write,
          implemented=False),  # Phase 5
]
STAGE_NAMES = [s.name for s in STAGES]
STAGE_PHASE = {s.name: s.phase for s in STAGES}

# True only when every stage is real. Until then no document is searchable, even if READY.
PIPELINE_SEARCHABLE = all(s.implemented for s in STAGES)
PLACEHOLDER_STAGES = [s.name for s in STAGES if not s.implemented]
