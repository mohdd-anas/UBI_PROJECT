"""Background processing: status transitions, failures, bounded retries, idempotency,
lease recovery after a worker crash/restart, fairness and concurrency."""

import os
import threading
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db import get_engine
from app.jobs import queue
from app.jobs.errors import LeaseLost
from app.jobs.runner import process_one
from tests.conftest import CORRUPT_PDF, db_all, db_scalar, make_image, make_pdf, run_worker_until_idle, upload

JUNIPER, MERIDIAN, OCR_LAB = "Juniper Transit", "Meridian Venue Works", "OCR and Recovery Lab"


def events(doc_id):
    return [(r.event, r.stage) for r in db_all(
        "SELECT event, stage FROM document_events WHERE document_id = :d ORDER BY id", d=doc_id)]


def status(client, client_id, doc_id):
    return client.get(f"/api/clients/{client_id}/documents/{doc_id}/status").json()


def _upload_one(client, client_id, name, data, **kw):
    r = upload(client, client_id, (name, data), **kw)
    assert r.status_code == 202, r.text
    return r.json()["results"][0]["document_id"]


# ---------------------------------------------------------------- happy path


def test_queued_to_processing_to_ready(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    before = db_scalar("SELECT index_version FROM clients WHERE id = :c", c=juniper)
    doc = _upload_one(asha, juniper, "three-pages.pdf", make_pdf(["line"], pages=3))
    assert status(asha, juniper, doc)["status"] == "QUEUED"

    assert run_worker_until_idle() == 1
    s = status(asha, juniper, doc)
    assert s["status"] == "READY" and s["attempts"] == 1 and s["failed_stage"] is None
    assert s["completed_stages"] == ["inspect", "extract", "structure", "index"]
    assert events(doc) == [
        ("QUEUED", None), ("PROCESSING", None),
        ("STAGE_COMPLETED", "inspect"), ("STAGE_COMPLETED", "extract"),
        ("STAGE_COMPLETED", "structure"), ("STAGE_COMPLETED", "index"),
        ("READY", None),  # set only by the final publish step, after index
    ]
    detail = asha.get(f"/api/clients/{juniper}/documents/{doc}").json()
    assert detail["page_count"] == 3 and [p["page_no"] for p in detail["pages"]] == [1, 2, 3]
    assert all(p["text_layer_chars"] > 0 for p in detail["pages"])
    # READY bumps the client's index version (used later to invalidate cached answers)
    assert db_scalar("SELECT index_version FROM clients WHERE id = :c", c=juniper) == before + 1


def test_images_are_inspected_as_one_page(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "scan.jpg", make_image("JPEG", size=(300, 200)))
    run_worker_until_idle()
    detail = asha.get(f"/api/clients/{juniper}/documents/{doc}").json()
    assert detail["status"] == "READY"
    (page,) = detail["pages"]
    assert {k: page[k] for k in ("page_no", "width", "height", "text_layer_chars")} == {
        "page_no": 1, "width": 300.0, "height": 200.0, "text_layer_chars": 0}
    # A blank image is extracted (OCR) and honestly reported as having no readable text.
    assert page["extracted"] is True and page["method"] == "ocr"
    assert "NO_TEXT_FOUND" in {w["code"] for w in page["warnings"]}


def test_ready_means_indexed_and_searchable(demo_world, login_as):
    """Final semantics (Phase 5): READY is set only by publish after the index stage
    committed, so a READY document has chunks and is searchable."""
    from app.jobs.stages import PIPELINE_SEARCHABLE, PLACEHOLDER_STAGES

    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf())
    run_worker_until_idle()
    s = status(asha, juniper, doc)
    assert s["status"] == "READY"
    assert PLACEHOLDER_STAGES == [] and PIPELINE_SEARCHABLE is True
    assert s["searchable"] is True and s["pipeline_placeholders"] == []
    assert db_scalar("SELECT count(*) FROM chunks WHERE document_id = :d", d=doc) > 0


def test_document_is_not_ready_when_indexing_has_not_succeeded(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True, job_retry_base_seconds=60)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf(), simulate_failure="index:transient:1")
    run_worker_until_idle()  # extract/structure done, index failed once, retry is backing off
    s = status(asha, juniper, doc)
    assert s["status"] == "QUEUED" and s["completed_stages"] == ["inspect", "extract", "structure"]
    assert s["searchable"] is False and ("READY", None) not in events(doc)
    assert db_scalar("SELECT count(*) FROM chunks WHERE document_id = :d", d=doc) == 0


def test_processing_phase_labels(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf())
    for stage, phase in [("extract", "EXTRACTING"), ("structure", "STRUCTURING"), ("index", "INDEXING")]:
        with get_engine().begin() as conn:
            conn.execute(text("UPDATE documents SET status = 'PROCESSING', current_stage = :s WHERE id = :d"),
                         {"s": stage, "d": doc})
        assert status(asha, juniper, doc)["phase"] == phase


# ---------------------------------------------------------------- failures


def test_corrupt_file_fails_in_extraction_without_retry_and_without_blocking_others(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, ("broken.pdf", CORRUPT_PDF), ("good.pdf", make_pdf()))
    bad, good = (x["document_id"] for x in r.json()["results"])
    run_worker_until_idle()

    s = status(asha, juniper, bad)
    assert s["status"] == "FAILED" and s["failed_stage"] == "EXTRACTION"
    assert s["error_code"] == "UNREADABLE_FILE" and s["attempts"] == 1  # permanent: no pointless retries
    assert s["retryable"] is False
    assert status(asha, juniper, good)["status"] == "READY"
    # A manual retry of an unreadable file is refused.
    assert asha.post(f"/api/clients/{juniper}/documents/{bad}/retry").status_code == 409


def test_retry_of_non_failed_document_is_refused(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf())
    assert asha.post(f"/api/clients/{juniper}/documents/{doc}/retry").status_code == 409  # QUEUED
    run_worker_until_idle()
    assert asha.post(f"/api/clients/{juniper}/documents/{doc}/retry").status_code == 409  # READY


def test_transient_indexing_failure_recovers_automatically(demo_world, login_as, settings_override):
    """Demo recovery path: one simulated transient error in indexing, then the automatic retry succeeds."""
    settings_override(enable_fault_injection=True)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf(pages=2), simulate_failure="index:transient:1")
    run_worker_until_idle()

    s = status(asha, juniper, doc)
    assert s["status"] == "READY" and s["attempts"] == 2
    ev = events(doc)
    assert ("RETRY_SCHEDULED", "index") in ev
    # Idempotency: the checkpointed stages were NOT redone and their output is not duplicated.
    assert ev.count(("STAGE_COMPLETED", "inspect")) == 1
    assert db_scalar("SELECT count(*) FROM document_pages WHERE document_id = :d", d=doc) == 2


def test_retries_are_bounded_then_failed_then_manual_retry_resumes(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf(pages=2), simulate_failure="index:transient:3")
    run_worker_until_idle()

    s = status(asha, juniper, doc)
    assert s["status"] == "FAILED" and s["failed_stage"] == "INDEXING"  # distinguishable from extraction
    assert s["error_code"] == "SIMULATED_TRANSIENT" and s["attempts"] == 3 and s["retryable"] is True
    assert [e for e in events(doc) if e[0] == "RETRY_SCHEDULED"] == [("RETRY_SCHEDULED", "index")] * 2

    r = asha.post(f"/api/clients/{juniper}/documents/{doc}/retry")
    assert r.status_code == 202 and r.json()["status"] == "QUEUED"
    run_worker_until_idle()
    s = status(asha, juniper, doc)
    assert s["status"] == "READY" and s["attempts"] == 1
    assert events(doc).count(("STAGE_COMPLETED", "inspect")) == 1  # resumed at index, not from scratch
    assert db_scalar("SELECT count(*) FROM document_pages WHERE document_id = :d", d=doc) == 2


def test_permanent_failure_in_extraction_is_not_retried(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf(), simulate_failure="extract:permanent:1")
    run_worker_until_idle()
    s = status(asha, juniper, doc)
    assert (s["status"], s["failed_stage"], s["attempts"]) == ("FAILED", "EXTRACTION", 1)


def test_backoff_delays_the_next_attempt(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True, job_retry_base_seconds=60)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf(), simulate_failure="index:transient:1")
    assert run_worker_until_idle() == 1  # the retry is not claimable yet
    s = status(asha, juniper, doc)
    assert s["status"] == "QUEUED" and s["attempts"] == 1 and s["next_attempt_at"] is not None


# ---------------------------------------------------------------- crash / restart recovery


def _crash_after_claim(worker_id):
    """Simulate a worker that claimed a job and then died (process killed / container restarted)."""
    with get_engine().connect() as conn:
        job = queue.claim(conn, worker_id)
        assert job is not None
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE jobs SET lease_until = now() - interval '1 second' WHERE id = :j"), {"j": job.id})
    return job


def test_job_of_a_crashed_worker_is_reclaimed_after_lease_expiry(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf())
    _crash_after_claim("worker-A")
    assert status(asha, juniper, doc)["status"] == "PROCESSING"

    assert run_worker_until_idle("worker-B") == 1
    s = status(asha, juniper, doc)
    assert s["status"] == "READY" and s["attempts"] == 2  # the crashed run counted
    assert ("LEASE_EXPIRED_RECLAIMED", None) in events(doc)


def test_a_job_that_keeps_crashing_workers_ends_failed(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = _upload_one(asha, juniper, "a.pdf", make_pdf())
    for i in range(3):  # max_attempts = 3
        _crash_after_claim(f"crashy-{i}")
    run_worker_until_idle("worker-B")
    s = status(asha, juniper, doc)
    assert (s["status"], s["error_code"]) == ("FAILED", "RETRIES_EXHAUSTED")


def test_stale_worker_cannot_write_after_losing_its_lease(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    _upload_one(asha, juniper, "a.pdf", make_pdf())
    job = _crash_after_claim("worker-A")  # A's lease expired...
    run_worker_until_idle("worker-B")  # ...B reclaimed and finished
    with get_engine().connect() as conn, pytest.raises(LeaseLost):
        queue.assert_lease(conn, job, "worker-A")  # A comes back to life: its writes are refused


def test_queued_jobs_survive_a_restart(demo_world, login_as):
    """No in-memory queue: jobs uploaded while no worker runs are processed when one starts."""
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    docs = [_upload_one(asha, juniper, f"{i}.pdf", make_pdf([str(i)])) for i in range(3)]
    get_engine().dispose()  # drop every pooled connection, as a process restart would
    assert run_worker_until_idle("fresh-worker") == 3
    assert {status(asha, juniper, d)["status"] for d in docs} == {"READY"}


# ---------------------------------------------------------------- fairness / concurrency


def test_busy_firm_does_not_starve_another_firm(demo_world, login_as, settings_override):
    settings_override(per_firm_max_running=1)
    owner_a = login_as("owner@ledgerline.demo")
    for i in range(4):
        _upload_one(owner_a, demo_world["clients"][JUNIPER], f"a{i}.pdf", make_pdf([f"a{i}"]))
    _upload_one(login_as("omar@northstar.demo"), demo_world["clients"][OCR_LAB], "b.pdf", make_pdf(["b"]))

    firm_a, firm_b = demo_world["firms"]["Ledgerline Associates"], demo_world["firms"]["Northstar Tax & Advisory"]
    with get_engine().connect() as conn:
        first = queue.claim(conn, "slot-1")
        second = queue.claim(conn, "slot-2")
        third = queue.claim(conn, "slot-3")
    assert str(first.firm_id) == firm_a  # oldest job
    assert str(second.firm_id) == firm_b  # firm A is at its cap, so firm B is served next
    assert third is None  # both firms at cap; remaining firm-A jobs wait


def test_concurrent_workers_never_process_the_same_job_twice(demo_world, login_as, settings_override):
    settings_override(per_firm_max_running=10)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    docs = [_upload_one(asha, juniper, f"{i}.pdf", make_pdf([f"doc {i}"])) for i in range(8)]

    def drain(wid):
        while process_one(wid):
            pass

    threads = [threading.Thread(target=drain, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for d in docs:
        assert status(asha, juniper, d)["status"] == "READY"
        assert events(d).count(("PROCESSING", None)) == 1


def test_stage_write_is_idempotent():
    """Re-running a stage's write replaces its rows instead of appending."""
    from types import SimpleNamespace

    from app.jobs.stages import PageInfo, inspect_write

    with get_engine().connect() as conn:
        firm = conn.execute(text("INSERT INTO firms (name) VALUES ('Idem') RETURNING id")).scalar_one()
        client = conn.execute(text("INSERT INTO clients (firm_id, name) VALUES (:f, 'C') RETURNING id"), {"f": firm}).scalar_one()
        doc_id = conn.execute(
            text("INSERT INTO documents (firm_id, client_id, filename, content_type, size_bytes, sha256) "
                 "VALUES (:f, :c, 'x.pdf', 'application/pdf', 1, repeat('a', 64)) RETURNING id"),
            {"f": firm, "c": client},
        ).scalar_one()
        doc = SimpleNamespace(id=doc_id, firm_id=firm, client_id=client)
        pages = [PageInfo(1, 595, 842, 10), PageInfo(2, 595, 842, 12)]
        inspect_write(conn, doc, pages)
        inspect_write(conn, doc, pages)
        assert conn.execute(text("SELECT count(*) FROM document_pages WHERE document_id = :d"), {"d": doc_id}).scalar() == 2
        conn.rollback()


# ---------------------------------------------------------------- supplied fixtures (optional)

FIXTURES_DIR = Path(os.environ.get("FIXTURES_DIR", Path(__file__).resolve().parents[1] / "UBI_SDE_Dense_Demo_Fixtures"))


@pytest.mark.skipif(not FIXTURES_DIR.is_dir(), reason="supplied fixtures not present (set FIXTURES_DIR)")
def test_all_supplied_fixtures_are_ingested_and_inspected(demo_world, login_as):
    owner, client = login_as("owner@northstar.demo"), demo_world["clients"][OCR_LAB]
    files = sorted(p for p in FIXTURES_DIR.glob("*/*") if p.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg"})
    r = upload(owner, client, *[(p.name, p.read_bytes()) for p in files])
    assert r.json()["summary"]["created"] == len(files) == 15
    run_worker_until_idle()

    docs = {d["filename"]: d for d in owner.get(f"/api/clients/{client}/documents").json()["documents"]}
    broken = docs.pop("corrupted_invoice_expected_failure.pdf")
    assert (broken["status"], broken["failed_stage"], broken["error_code"]) == ("FAILED", "EXTRACTION", "UNREADABLE_FILE")
    assert {d["status"] for d in docs.values()} == {"READY"}
    assert docs["02_vendor_agreement_24_pages.pdf"]["page_count"] == 24
    assert docs["04_GST_sectionwise_invoice_register.pdf"]["page_count"] == 7
    assert docs["timber_invoice_handwritten_rotated.jpg"]["page_count"] == 1
