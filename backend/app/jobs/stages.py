"""Pipeline stages.

Each stage has two halves:
  compute(doc, data) -> result     pure work, NO database access (may be slow: OCR, models)
  write(conn, doc, result)         persists the result; runs inside the runner's transaction

write() must be idempotent: it REPLACES everything the stage owns for this document
(delete-then-insert by document_id), so re-running a stage after a crash or retry
never duplicates rows.

Public processing phases (documents.current_stage -> phase shown to users):
    inspect, extract -> EXTRACTING     structure -> STRUCTURING     index -> INDEXING
and only the runner's final publish step sets READY, after EVERY stage (including
index) has succeeded.

TEMPORARY (development only): stages with implemented=False are placeholders that
do nothing yet. While any placeholder remains, READY means "the pipeline ran to the
end", NOT "searchable": PIPELINE_SEARCHABLE is False and the API reports
searchable=false for every document. Search (Phase 5) must filter
documents.status = 'READY' and relies on index being real by then.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, text

from app.config import get_settings
from app.jobs.errors import PermanentError


@dataclass(frozen=True)
class Stage:
    name: str
    phase: str  # public label while running: EXTRACTING | STRUCTURING | INDEXING
    failure_kind: str  # reported as documents.failed_stage: EXTRACTION or INDEXING
    compute: Callable[[Row, bytes], Any]
    write: Callable[[Connection, Row, Any], None]
    implemented: bool = True


# ------------------------------------------------------------------ inspect (real)


@dataclass(frozen=True)
class PageInfo:
    page_no: int
    width: float
    height: float
    text_layer_chars: int


def inspect_compute(doc: Row, data: bytes) -> list[PageInfo]:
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


# ------------------------------------------------------------------ placeholders


def _not_yet_implemented_compute(doc: Row, data: bytes) -> None:
    return None


def _not_yet_implemented_write(conn: Connection, doc: Row, result: None) -> None:
    return None


STAGES: list[Stage] = [
    Stage("inspect", "EXTRACTING", "EXTRACTION", inspect_compute, inspect_write),
    Stage("extract", "EXTRACTING", "EXTRACTION", _not_yet_implemented_compute, _not_yet_implemented_write,
          implemented=False),  # Phase 3
    Stage("structure", "STRUCTURING", "EXTRACTION", _not_yet_implemented_compute, _not_yet_implemented_write,
          implemented=False),  # Phase 4
    Stage("index", "INDEXING", "INDEXING", _not_yet_implemented_compute, _not_yet_implemented_write,
          implemented=False),  # Phase 5
]
STAGE_NAMES = [s.name for s in STAGES]
STAGE_PHASE = {s.name: s.phase for s in STAGES}

# True only when every stage is real. Until then no document is searchable, even if READY.
PIPELINE_SEARCHABLE = all(s.implemented for s in STAGES)
PLACEHOLDER_STAGES = [s.name for s in STAGES if not s.implemented]
