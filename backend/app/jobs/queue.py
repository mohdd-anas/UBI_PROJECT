"""Durable job queue on PostgreSQL.

State lives in the `jobs` table, so nothing is lost on restart:
  queued   -> waiting (run_after may be in the future during backoff)
  running  -> claimed by a worker holding a lease (lease_until)
  succeeded / failed -> terminal (a user-requested retry moves failed back to queued)

Claiming uses SELECT ... FOR UPDATE SKIP LOCKED, so concurrent workers never take
the same job. A job whose lease has expired (worker crashed / was restarted) is
claimable again; the crashed run still counts as an attempt, so a job that keeps
crashing a worker ends FAILED instead of looping forever.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, text

from app.config import get_settings
from app.jobs.errors import LeaseLost


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    document_id: UUID
    firm_id: UUID
    client_id: UUID
    attempts: int
    max_attempts: int
    fault_injection: str | None
    reclaimed: bool  # True if taken over from a worker whose lease expired


CLAIM_SQL = text(
    """
    WITH running AS (
        SELECT firm_id, count(*) AS n
        FROM jobs
        WHERE status = 'running' AND lease_until > now()
        GROUP BY firm_id
    ), candidate AS (
        SELECT j.id, j.status AS prev_status
        FROM jobs j
        LEFT JOIN running r ON r.firm_id = j.firm_id
        WHERE ((j.status = 'queued' AND j.run_after <= now())
               OR (j.status = 'running' AND j.lease_until <= now()))
          AND COALESCE(r.n, 0) < :per_firm_cap
        ORDER BY COALESCE(r.n, 0), j.run_after, j.created_at   -- least-busy firm first, then oldest
        LIMIT 1
        FOR UPDATE OF j SKIP LOCKED
    )
    UPDATE jobs
    SET status = 'running', attempts = jobs.attempts + 1, locked_by = :worker,
        lease_until = now() + make_interval(secs => :lease), updated_at = now()
    FROM candidate
    WHERE jobs.id = candidate.id
    RETURNING jobs.id, jobs.document_id, jobs.firm_id, jobs.client_id, jobs.attempts,
              jobs.max_attempts, jobs.fault_injection, candidate.prev_status
    """
)


def record_event(conn: Connection, job_or_doc, event: str, *, attempt=None, stage=None, detail=None) -> None:
    conn.execute(
        text(
            "INSERT INTO document_events (firm_id, client_id, document_id, event, attempt, stage, detail) "
            "VALUES (:f, :c, :d, :e, :a, :s, :x)"
        ),
        {
            "f": job_or_doc.firm_id, "c": job_or_doc.client_id,
            "d": getattr(job_or_doc, "document_id", None) or job_or_doc.id,
            "e": event, "a": attempt, "s": stage, "x": detail,
        },
    )


def claim(conn: Connection, worker_id: str) -> ClaimedJob | None:
    """Claim one job and mark its document PROCESSING. Commits."""
    s = get_settings()
    row = conn.execute(
        CLAIM_SQL, {"worker": worker_id, "lease": s.job_lease_seconds, "per_firm_cap": s.per_firm_max_running}
    ).first()
    if row is None:
        conn.rollback()
        return None
    job = ClaimedJob(
        id=row.id, document_id=row.document_id, firm_id=row.firm_id, client_id=row.client_id,
        attempts=row.attempts, max_attempts=row.max_attempts, fault_injection=row.fault_injection,
        reclaimed=row.prev_status == "running",
    )
    conn.execute(
        text("UPDATE documents SET status = 'PROCESSING', updated_at = now() WHERE id = :d"), {"d": job.document_id}
    )
    if job.reclaimed:
        record_event(conn, job, "LEASE_EXPIRED_RECLAIMED", attempt=job.attempts - 1,
                     detail="previous worker stopped before finishing; its attempt is counted")
    record_event(conn, job, "PROCESSING", attempt=job.attempts, detail=f"worker {worker_id}")
    conn.commit()
    return job


def assert_lease(conn: Connection, job: ClaimedJob, worker_id: str) -> None:
    """Inside a write transaction: prove we still own the job and renew the lease.

    The UPDATE also row-locks the job until commit, so no other worker can reclaim
    it while this transaction writes stage output.
    """
    owned = conn.execute(
        text(
            "UPDATE jobs SET lease_until = now() + make_interval(secs => :lease), updated_at = now() "
            "WHERE id = :j AND locked_by = :w AND status = 'running' RETURNING id"
        ),
        {"j": job.id, "w": worker_id, "lease": get_settings().job_lease_seconds},
    ).first()
    if owned is None:
        raise LeaseLost(f"job {job.id} is no longer owned by {worker_id}")


def backoff_seconds(attempt: int) -> float:
    return get_settings().job_retry_base_seconds * (2 ** max(attempt - 1, 0))


def requeue_failed(conn: Connection, firm_id: UUID, client_id: UUID, document_id: UUID, user_id: UUID) -> bool:
    """User-requested retry of a FAILED document. Resumes from the first incomplete
    stage (completed stages are checkpointed). Clears any injected fault. Caller commits."""
    updated = conn.execute(
        text(
            "UPDATE jobs SET status = 'queued', attempts = 0, run_after = now(), locked_by = NULL, "
            "lease_until = NULL, last_error = NULL, finished_at = NULL, fault_injection = NULL, updated_at = now() "
            "WHERE document_id = :d AND client_id = :c AND firm_id = :f AND status = 'failed' RETURNING id"
        ),
        {"d": document_id, "c": client_id, "f": firm_id},
    ).first()
    if updated is None:
        return False
    conn.execute(
        text(
            "UPDATE documents SET status = 'QUEUED', failed_stage = NULL, error_code = NULL, error_message = NULL, "
            "current_stage = NULL, updated_at = now() WHERE id = :d"
        ),
        {"d": document_id},
    )
    conn.execute(
        text(
            "INSERT INTO document_events (firm_id, client_id, document_id, event, detail) "
            "VALUES (:f, :c, :d, 'RETRY_REQUESTED', :x)"
        ),
        {"f": firm_id, "c": client_id, "d": document_id, "x": f"by user {user_id}"},
    )
    return True
