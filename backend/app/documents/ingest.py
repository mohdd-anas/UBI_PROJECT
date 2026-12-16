"""Upload ingestion: validate, hash, deduplicate, store, enqueue. No extraction here.

Identity is (client workspace, SHA-256 of the bytes). The filename is metadata only:
  same bytes, same client       -> the existing document is returned (no new document/job)
  same bytes, different client  -> a separate document (tenants never share records)
  same filename, different bytes -> a separate document
"""

import hashlib
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, text

from app.config import get_settings
from app.jobs.queue import record_event

PDF, PNG, JPEG = "application/pdf", "image/png", "image/jpeg"


def sniff_content_type(data: bytes) -> str | None:
    """Decide the type from the bytes themselves (magic numbers), never the extension."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if b"%PDF-" in data[:1024]:  # PDF spec allows the header anywhere in the first 1024 bytes
        return PDF
    return None


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_filename(name: str | None) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = _CONTROL.sub("", base).strip() or "upload"
    return base[-200:]


@dataclass
class UploadResult:
    filename: str
    outcome: str  # created | duplicate | rejected
    http_status: int  # per-file status: 202 created, 200 duplicate, 4xx rejected
    document_id: UUID | None = None
    job_id: UUID | None = None
    status: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    content_type: str | None = None
    reason: str | None = None
    detail: str | None = None
    duplicate_of_filename: str | None = None

    def as_dict(self) -> dict:
        d = {k: (str(v) if isinstance(v, UUID) else v) for k, v in self.__dict__.items()}
        d["duplicate"] = self.outcome == "duplicate"
        return d


def _reject(conn, firm_id, client_id, user_id, filename, size, sha, status, reason, detail) -> UploadResult:
    conn.execute(
        text(
            "INSERT INTO upload_events (firm_id, client_id, user_id, filename, size_bytes, sha256, outcome, reason) "
            "VALUES (:f, :c, :u, :n, :s, :h, 'rejected', :r)"
        ),
        {"f": firm_id, "c": client_id, "u": user_id, "n": filename, "s": size, "h": sha, "r": reason},
    )
    conn.commit()
    return UploadResult(filename, "rejected", status, sha256=sha, size_bytes=size, reason=reason, detail=detail)


def ingest_file(
    conn: Connection,
    *,
    firm_id: UUID,
    client_id: UUID,
    user_id: UUID,
    filename: str | None,
    data: bytes,
    fault_injection: str | None = None,
) -> UploadResult:
    """Validate and store one file; commits its own transaction so files in a batch are independent."""
    s = get_settings()
    name = clean_filename(filename)
    size = len(data)
    if size == 0:
        return _reject(conn, firm_id, client_id, user_id, name, 0, None, 422, "EMPTY_FILE", "File is empty")
    if size > s.max_upload_bytes:
        return _reject(conn, firm_id, client_id, user_id, name, size, None, 413, "FILE_TOO_LARGE",
                       f"Limit is {s.max_upload_bytes} bytes per file")
    content_type = sniff_content_type(data)
    if content_type is None:
        return _reject(conn, firm_id, client_id, user_id, name, size, None, 415, "UNSUPPORTED_TYPE",
                       "Only PDF, PNG and JPEG files are accepted (detected from file contents)")
    sha = hashlib.sha256(data).hexdigest()

    # Serialize uploads per client workspace so the limit checks and dedup cannot race.
    conn.execute(
        text("SELECT id FROM clients WHERE id = :c AND firm_id = :f FOR UPDATE"), {"c": client_id, "f": firm_id}
    ).one()

    existing = conn.execute(
        text(
            "SELECT d.id, d.status, d.filename, j.id AS job_id FROM documents d JOIN jobs j ON j.document_id = d.id "
            "WHERE d.client_id = :c AND d.firm_id = :f AND d.sha256 = :h"
        ),
        {"c": client_id, "f": firm_id, "h": sha},
    ).first()
    if existing:
        conn.execute(
            text(
                "INSERT INTO upload_events (firm_id, client_id, user_id, filename, size_bytes, sha256, outcome, "
                "document_id, reason) VALUES (:f, :c, :u, :n, :s, :h, 'duplicate', :d, 'SAME_BYTES_IN_WORKSPACE')"
            ),
            {"f": firm_id, "c": client_id, "u": user_id, "n": name, "s": size, "h": sha, "d": existing.id},
        )
        conn.commit()
        return UploadResult(
            name, "duplicate", 200, document_id=existing.id, job_id=existing.job_id, status=existing.status,
            sha256=sha, size_bytes=size, content_type=content_type, reason="SAME_BYTES_IN_WORKSPACE",
            duplicate_of_filename=existing.filename,
        )

    counts = conn.execute(
        text(
            "SELECT count(*) AS total, count(*) FILTER (WHERE content_type = 'application/pdf') AS pdfs "
            "FROM documents WHERE client_id = :c AND firm_id = :f AND status <> 'FAILED'"
        ),
        {"c": client_id, "f": firm_id},
    ).one()
    if content_type == PDF and counts.pdfs >= s.max_pdfs_per_client:
        conn.rollback()
        return _reject(conn, firm_id, client_id, user_id, name, size, sha, 409, "PDF_LIMIT_REACHED",
                       f"This workspace already has {s.max_pdfs_per_client} PDFs")
    if counts.total >= s.max_documents_per_client:
        conn.rollback()
        return _reject(conn, firm_id, client_id, user_id, name, size, sha, 409, "DOCUMENT_LIMIT_REACHED",
                       f"This workspace already has {s.max_documents_per_client} documents")

    doc = conn.execute(
        text(
            "INSERT INTO documents (firm_id, client_id, filename, content_type, size_bytes, sha256, uploaded_by) "
            "VALUES (:f, :c, :n, :t, :s, :h, :u) RETURNING id, firm_id, client_id"
        ),
        {"f": firm_id, "c": client_id, "n": name, "t": content_type, "s": size, "h": sha, "u": user_id},
    ).one()
    conn.execute(text("INSERT INTO document_blobs (document_id, data) VALUES (:d, :b)"), {"d": doc.id, "b": data})
    job_id = conn.execute(
        text(
            "INSERT INTO jobs (firm_id, client_id, document_id, max_attempts, fault_injection) "
            "VALUES (:f, :c, :d, :m, :x) RETURNING id"
        ),
        {"f": firm_id, "c": client_id, "d": doc.id, "m": s.job_max_attempts, "x": fault_injection},
    ).scalar_one()
    record_event(conn, doc, "QUEUED", detail=f"uploaded as {name}")
    conn.execute(
        text(
            "INSERT INTO upload_events (firm_id, client_id, user_id, filename, size_bytes, sha256, outcome, document_id) "
            "VALUES (:f, :c, :u, :n, :s, :h, 'created', :d)"
        ),
        {"f": firm_id, "c": client_id, "u": user_id, "n": name, "s": size, "h": sha, "d": doc.id},
    )
    conn.commit()
    return UploadResult(
        name, "created", 202, document_id=doc.id, job_id=job_id, status="QUEUED", sha256=sha, size_bytes=size,
        content_type=content_type,
    )
