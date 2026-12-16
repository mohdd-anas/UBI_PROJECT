"""Document routes. All are under /api/clients/{client_id} and depend on get_client_context;
a document is only ever looked up together with the authorized firm_id + client_id."""

from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, Row, text

from app.authz import ClientContext, forbidden, get_client_context
from app.config import get_settings
from app.db import get_db, get_engine
from app.documents.ingest import ingest_file
from app.jobs import faults
from app.jobs.errors import NON_RETRYABLE_CODES
from app.jobs.queue import requeue_failed
from app.jobs.stages import PIPELINE_SEARCHABLE, PLACEHOLDER_STAGES, STAGE_NAMES, STAGE_PHASE

router = APIRouter(prefix="/api/clients/{client_id}/documents", tags=["documents"])

MULTIPART_OVERHEAD = 1024 * 1024


@router.post("")
async def upload_documents(request: Request, ctx: ClientContext = Depends(get_client_context)) -> JSONResponse:
    """Multipart upload, field name `files` (repeatable). Authorization has already run
    (dependency) before the body is read. Returns immediately; processing is async."""
    s = get_settings()
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > s.max_files_per_upload * s.max_upload_bytes + MULTIPART_OVERHEAD:
        raise HTTPException(status_code=413, detail="Request body too large")
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(status_code=415, detail="Use multipart/form-data with one or more `files` fields")

    form = await request.form(max_files=s.max_files_per_upload + 1, max_fields=5)
    files = [f for f in form.getlist("files") if hasattr(f, "read")]
    if not files:
        raise HTTPException(status_code=422, detail="No files provided (multipart field name: `files`)")
    if len(files) > s.max_files_per_upload:
        raise HTTPException(status_code=413, detail=f"At most {s.max_files_per_upload} files per request")

    fault = form.get("simulate_failure") or None
    if fault is not None:
        if not s.enable_fault_injection:
            raise HTTPException(status_code=400, detail="Fault injection is disabled on this server")
        try:
            faults.validate_spec(str(fault), STAGE_NAMES)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Read at most limit+1 bytes per file: enough to detect "too large" without buffering more.
    payloads = [(f.filename, await f.read(s.max_upload_bytes + 1)) for f in files]
    await form.close()

    def _ingest_all() -> list[dict]:
        with get_engine().connect() as conn:
            return [
                ingest_file(
                    conn, firm_id=ctx.firm_id, client_id=ctx.client_id, user_id=ctx.user_id,
                    filename=name, data=data, fault_injection=fault,
                ).as_dict()
                for name, data in payloads
            ]

    results = await run_in_threadpool(_ingest_all)
    statuses = {r["http_status"] for r in results}
    if 202 in statuses:
        code = 202  # at least one new document accepted for background processing
    elif 200 in statuses:
        code = 200  # only duplicates (and maybe rejections)
    else:
        code = statuses.pop() if len(statuses) == 1 else 422
    summary = {k: sum(r["outcome"] == k for r in results) for k in ("created", "duplicate", "rejected")}
    return JSONResponse({"results": results, "summary": summary}, status_code=code)


def load_document(db: Connection, ctx: ClientContext, document_id: UUID) -> Row:
    """The ONLY way routes fetch a document: scoped by the authorized firm and client."""
    row = db.execute(
        text(
            """
            SELECT d.id, d.filename, d.content_type, d.size_bytes, d.sha256, d.page_count, d.status,
                   d.current_stage, d.completed_stages, d.failed_stage, d.error_code, d.error_message,
                   d.created_at, d.updated_at, d.ready_at,
                   j.id AS job_id, j.status AS job_status, j.attempts, j.max_attempts, j.run_after, j.last_error
            FROM documents d JOIN jobs j ON j.document_id = d.id
            WHERE d.id = :d AND d.client_id = :c AND d.firm_id = :f
            """
        ),
        {"d": document_id, "c": ctx.client_id, "f": ctx.firm_id},
    ).first()
    if row is None:
        raise forbidden()
    return row


def _status_payload(r: Row) -> dict:
    return {
        "document_id": str(r.id),
        "job_id": str(r.job_id),
        "status": r.status,
        "stage": r.current_stage,
        "phase": STAGE_PHASE.get(r.current_stage) if r.status == "PROCESSING" else None,
        # READY is set only after every stage succeeded. searchable additionally requires that
        # the pipeline has no placeholder stages left (see app.jobs.stages, temporary).
        "searchable": r.status == "READY" and PIPELINE_SEARCHABLE,
        "pipeline_placeholders": PLACEHOLDER_STAGES,
        "completed_stages": list(r.completed_stages),
        "failed_stage": r.failed_stage,
        "error_code": r.error_code,
        "error_message": r.error_message,
        "retryable": r.status == "FAILED" and r.error_code not in NON_RETRYABLE_CODES,
        "attempts": r.attempts,
        "max_attempts": r.max_attempts,
        "next_attempt_at": r.run_after.isoformat() if r.status == "QUEUED" and r.attempts > 0 else None,
        "ready_at": r.ready_at.isoformat() if r.ready_at else None,
        "updated_at": r.updated_at.isoformat(),
    }


def _summary(r: Row) -> dict:
    return {
        **_status_payload(r),
        "filename": r.filename,
        "content_type": r.content_type,
        "size_bytes": r.size_bytes,
        "sha256": r.sha256,
        "page_count": r.page_count,
        "created_at": r.created_at.isoformat(),
    }


@router.get("")
def list_documents(ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)) -> dict:
    rows = db.execute(
        text(
            """
            SELECT d.id, d.filename, d.content_type, d.size_bytes, d.sha256, d.page_count, d.status,
                   d.current_stage, d.completed_stages, d.failed_stage, d.error_code, d.error_message,
                   d.created_at, d.updated_at, d.ready_at,
                   j.id AS job_id, j.status AS job_status, j.attempts, j.max_attempts, j.run_after, j.last_error
            FROM documents d JOIN jobs j ON j.document_id = d.id
            WHERE d.client_id = :c AND d.firm_id = :f
            ORDER BY d.created_at DESC
            """
        ),
        {"c": ctx.client_id, "f": ctx.firm_id},
    ).all()
    return {"documents": [_summary(r) for r in rows]}


@router.get("/{document_id}")
def get_document(
    document_id: UUID, ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)
) -> dict:
    doc = load_document(db, ctx, document_id)
    pages = db.execute(
        text(
            "SELECT page_no, width, height, text_layer_chars FROM document_pages "
            "WHERE document_id = :d AND client_id = :c AND firm_id = :f ORDER BY page_no"
        ),
        {"d": doc.id, "c": ctx.client_id, "f": ctx.firm_id},
    ).all()
    events = db.execute(
        text(
            "SELECT event, attempt, stage, detail, created_at FROM document_events "
            "WHERE document_id = :d AND client_id = :c AND firm_id = :f ORDER BY id"
        ),
        {"d": doc.id, "c": ctx.client_id, "f": ctx.firm_id},
    ).all()
    return {
        **_summary(doc),
        "pages": [
            {"page_no": p.page_no, "width": p.width, "height": p.height, "text_layer_chars": p.text_layer_chars}
            for p in pages
        ],
        "events": [
            {"event": e.event, "attempt": e.attempt, "stage": e.stage, "detail": e.detail,
             "at": e.created_at.isoformat()}
            for e in events
        ],
    }


@router.get("/{document_id}/status")
def get_status(
    document_id: UUID, ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)
) -> dict:
    return _status_payload(load_document(db, ctx, document_id))


@router.post("/{document_id}/retry", status_code=202)
def retry_document(
    document_id: UUID, ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)
) -> dict:
    doc = load_document(db, ctx, document_id)
    if doc.status != "FAILED":
        raise HTTPException(status_code=409, detail=f"Only FAILED documents can be retried (status is {doc.status})")
    if doc.error_code in NON_RETRYABLE_CODES:
        raise HTTPException(
            status_code=409,
            detail=f"{doc.error_code}: the file itself cannot be processed; upload a corrected file instead",
        )
    if not requeue_failed(db, ctx.firm_id, ctx.client_id, doc.id, ctx.user_id):
        raise HTTPException(status_code=409, detail="Document is no longer in a retryable state")
    db.commit()
    return _status_payload(load_document(db, ctx, document_id))


@router.get("/{document_id}/file")
def download_original(
    document_id: UUID, ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)
) -> Response:
    doc = load_document(db, ctx, document_id)
    data = db.execute(text("SELECT data FROM document_blobs WHERE document_id = :d"), {"d": doc.id}).scalar_one()
    return Response(
        content=bytes(data),
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(doc.filename)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
