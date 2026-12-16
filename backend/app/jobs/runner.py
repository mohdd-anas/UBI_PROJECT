"""Runs one claimed job through the pipeline.

    claim -> for each stage not yet checkpointed:
                 [load (short read)] -> compute (no DB) ->  [txn: assert lease, write output, checkpoint stage]
          -> [txn: assert lease, document READY, job succeeded, bump client index_version]

Failures:
    PermanentError                  -> document FAILED now (failed_stage = EXTRACTION|INDEXING)
    TransientError / unexpected     -> re-queued with exponential backoff while attempts remain,
                                       otherwise FAILED
    LeaseLost                       -> stop quietly; the job now belongs to another worker
"""

import logging

from sqlalchemy import Connection, text

from app.config import get_settings
from app.db import get_engine
from app.jobs import faults, queue
from app.jobs.errors import LeaseLost, PermanentError, StageError
from app.jobs.stages import STAGES, Stage, StageContext

log = logging.getLogger("practicedesk.jobs")


def process_one(worker_id: str) -> bool:
    """Claim and run at most one job. Returns True if a job was claimed."""
    with get_engine().connect() as conn:
        job = queue.claim(conn, worker_id)
        if job is None:
            return False
        try:
            if job.attempts > job.max_attempts:  # only reachable after repeated worker crashes
                raise PermanentError("RETRIES_EXHAUSTED", f"no attempts left after {job.max_attempts}")
            _run_pipeline(conn, job, worker_id)
        except LeaseLost as exc:
            conn.rollback()
            log.warning("%s", exc)
        except Exception as exc:  # classify and record; never let one job kill the worker
            conn.rollback()
            _handle_failure(conn, job, worker_id, exc)
    return True


def _load_document(conn: Connection, job):
    return conn.execute(
        text(
            "SELECT id, firm_id, client_id, content_type, completed_stages FROM documents "
            "WHERE id = :d AND firm_id = :f AND client_id = :c"
        ),
        {"d": job.document_id, "f": job.firm_id, "c": job.client_id},
    ).one()


def _run_pipeline(conn: Connection, job, worker_id: str) -> None:
    doc = _load_document(conn, job)
    data = conn.execute(text("SELECT data FROM document_blobs WHERE document_id = :d"), {"d": doc.id}).scalar_one()
    conn.rollback()  # end the read transaction; stage compute must not hold one open

    for stage in STAGES:
        if stage.name in doc.completed_stages:
            continue  # checkpointed by an earlier attempt: skip, do not redo or duplicate
        _set_current_stage(conn, job, worker_id, stage)
        faults.maybe_inject(job.fault_injection, stage.name, job.attempts)
        inputs = None
        if stage.load:
            inputs = stage.load(conn, doc)
            conn.rollback()  # short read only; compute runs without an open transaction
        result = stage.compute(doc, data, StageContext(heartbeat=_heartbeat(job, worker_id), inputs=inputs))
        queue.assert_lease(conn, job, worker_id)
        stage.write(conn, doc, result)
        conn.execute(
            text(
                "UPDATE documents SET completed_stages = array_append(completed_stages, :s), updated_at = now() "
                "WHERE id = :d AND NOT (:s = ANY(completed_stages))"
            ),
            {"s": stage.name, "d": doc.id},
        )
        queue.record_event(conn, job, "STAGE_COMPLETED", attempt=job.attempts, stage=stage.name)
        conn.commit()

    # Publish: the document becomes READY atomically with the client's index version bump.
    queue.assert_lease(conn, job, worker_id)
    conn.execute(
        text(
            "UPDATE documents SET status = 'READY', current_stage = NULL, ready_at = now(), updated_at = now() "
            "WHERE id = :d"
        ),
        {"d": doc.id},
    )
    conn.execute(
        text(
            "UPDATE jobs SET status = 'succeeded', locked_by = NULL, lease_until = NULL, finished_at = now(), "
            "updated_at = now() WHERE id = :j"
        ),
        {"j": job.id},
    )
    conn.execute(
        text("UPDATE clients SET index_version = index_version + 1 WHERE id = :c AND firm_id = :f"),
        {"c": job.client_id, "f": job.firm_id},
    )
    queue.record_event(conn, job, "READY", attempt=job.attempts)
    conn.commit()


def _heartbeat(job, worker_id: str):
    """Renews the lease during long stage work (own short transaction, no open txn on conn).
    Raises LeaseLost if another worker has reclaimed the job, which stops the work early."""
    import time

    last = [time.monotonic()]
    interval = max(1.0, get_settings().job_lease_seconds / 3)

    def beat() -> None:
        if time.monotonic() - last[0] < interval:
            return
        with get_engine().connect() as c:
            queue.assert_lease(c, job, worker_id)
            c.commit()
        last[0] = time.monotonic()

    return beat


def _set_current_stage(conn: Connection, job, worker_id: str, stage: Stage) -> None:
    queue.assert_lease(conn, job, worker_id)
    conn.execute(
        text("UPDATE documents SET current_stage = :s, updated_at = now() WHERE id = :d"),
        {"s": stage.name, "d": job.document_id},
    )
    conn.commit()


def _current_stage(conn: Connection, job) -> Stage:
    name = conn.execute(text("SELECT current_stage FROM documents WHERE id = :d"), {"d": job.document_id}).scalar()
    return next((s for s in STAGES if s.name == name), STAGES[0])


def _handle_failure(conn: Connection, job, worker_id: str, exc: Exception) -> None:
    stage = _current_stage(conn, job)
    if isinstance(exc, StageError):
        code, message = exc.code, exc.message
    else:
        code, message = "INTERNAL_ERROR", f"{type(exc).__name__}: {exc}"
        log.exception("unexpected error in job %s stage %s", job.id, stage.name)
    message = message[:1000]
    retryable = not isinstance(exc, PermanentError) and job.attempts < job.max_attempts

    try:
        queue.assert_lease(conn, job, worker_id)
    except LeaseLost:
        conn.rollback()
        return

    if retryable:
        delay = queue.backoff_seconds(job.attempts)
        conn.execute(
            text(
                "UPDATE jobs SET status = 'queued', locked_by = NULL, lease_until = NULL, last_error = :e, "
                "run_after = now() + make_interval(secs => :delay), updated_at = now() WHERE id = :j"
            ),
            {"e": f"{code}: {message}", "delay": delay, "j": job.id},
        )
        conn.execute(
            text("UPDATE documents SET status = 'QUEUED', updated_at = now() WHERE id = :d"), {"d": job.document_id}
        )
        queue.record_event(conn, job, "RETRY_SCHEDULED", attempt=job.attempts, stage=stage.name,
                           detail=f"{code}: {message} (next attempt in {delay:.0f}s)")
    else:
        conn.execute(
            text(
                "UPDATE jobs SET status = 'failed', locked_by = NULL, lease_until = NULL, last_error = :e, "
                "finished_at = now(), updated_at = now() WHERE id = :j"
            ),
            {"e": f"{code}: {message}", "j": job.id},
        )
        conn.execute(
            text(
                "UPDATE documents SET status = 'FAILED', failed_stage = :k, error_code = :c, error_message = :m, "
                "updated_at = now() WHERE id = :d"
            ),
            {"k": stage.failure_kind, "c": code, "m": message, "d": job.document_id},
        )
        queue.record_event(conn, job, "FAILED", attempt=job.attempts, stage=stage.name, detail=f"{code}: {message}")
    conn.commit()
