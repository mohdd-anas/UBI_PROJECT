"""Structured extraction through the real worker, database and API: storage (NUMERIC, NULL
vs 0, tenant columns), the /structured endpoint and export, authorization, idempotency,
partial-failure recovery and how structuring failures map onto the pipeline."""

from decimal import Decimal

import pytest

from tests import synthetic as S
from tests.conftest import db_all, db_scalar, run_worker_until_idle, upload

JUNIPER, MERIDIAN = "Juniper Transit", "Meridian Venue Works"
TABLES = ["document_structures", "extracted_fields", "line_items", "extraction_warnings"]


def sample_invoice() -> bytes:
    """A genuine zero row, a row with no quantity/rate, a tax line and a printed total that
    is off by 1.00 (so a reconciliation warning exists)."""
    return S.invoice_pdf(
        [(50, 50, "TAX INVOICE"), (50, 70, "Invoice No: API-77"), (300, 70, "Date: 2026-12-01"),
         (50, 90, "Seller: Kestrel Paper Mills"), (300, 90, "Currency: INR")],
        ["Description", "Qty", "Rate", "Amount"],
        [["Free sample", "1", "0.00", "0.00"], ["Annual support", "", "", "1,000.00"], ["Paper ream", "4", "250.00", "1,000.00"]],
        summary_rows=[["", "", "Subtotal", "2,000.00"], ["", "", "GST", "360.00"], ["", "", "Total", "2,361.00"]],
    )


@pytest.fixture
def doc(demo_world, login_as):
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, ("api-77.pdf", sample_invoice()))
    document_id = r.json()["results"][0]["document_id"]
    run_worker_until_idle()
    return {"client": juniper, "id": document_id, "url": f"/api/clients/{juniper}/documents/{document_id}"}


def counts(document_id) -> dict:
    return {t: db_scalar(f"SELECT count(*) FROM {t} WHERE document_id = :d", d=document_id) for t in TABLES}


def snapshot(document_id):
    return (
        db_all("SELECT name, ordinal, value_text, value_numeric, value_date, status, page_no, line_ids "
               "FROM extracted_fields WHERE document_id = :d ORDER BY name, ordinal", d=document_id),
        db_all("SELECT item_no, description, quantity, unit_price, amount, status, line_ids "
               "FROM line_items WHERE document_id = :d ORDER BY item_no", d=document_id),
        db_all("SELECT ordinal, code, calculated, displayed, difference FROM extraction_warnings "
               "WHERE document_id = :d ORDER BY ordinal", d=document_id),
    )


def test_structured_endpoint_contract(doc, login_as):
    asha = login_as("asha@ledgerline.demo")
    r = asha.get(f"{doc['url']}/structured")
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    body = r.json()
    assert body["schema"] == "practicedesk.structured/1" and body["document_id"] == doc["id"]
    assert set(body) >= {"document_type", "fields", "parties", "line_items", "totals", "reconciliation", "warnings"}
    assert body["document_type"]["type"] == "invoice"
    assert body["fields"]["invoice_number"]["value"] == "API-77"
    assert body["parties"]["seller"]["name"]["value"] == "Kestrel Paper Mills"
    assert body["totals"]["total"]["value"] == "2361.00"  # money is a decimal string, never a float
    ev = body["fields"]["invoice_number"]["evidence"]
    assert ev["page_no"] == 1 and ev["line_ids"] and len(ev["bbox"]) == 4
    # the evidence link opens the cited page through the same authorization
    page = asha.get(body["evidence_links"]["page"].replace("{page_no}", str(ev["page_no"]))).json()
    assert set(ev["line_ids"]) <= {l["id"] for l in page["layout"]["lines"]}
    assert asha.get(body["evidence_links"]["page_image"].replace("{page_no}", "1")).status_code == 200
    mismatch = next(w for w in body["warnings"] if w["code"] == "TOTAL_MISMATCH")
    assert (mismatch["calculated"], mismatch["displayed"], mismatch["difference"]) == ("2360.00", "2361.00", "1.00")
    assert body["needs_review"] is True


def test_missing_is_null_and_zero_is_zero_in_the_database(doc):
    rows = db_all("SELECT item_no, description, quantity, unit_price, amount FROM line_items "
                  "WHERE document_id = :d ORDER BY item_no", d=doc["id"])
    free, support, paper = rows
    assert (free.quantity, free.unit_price, free.amount) == (Decimal("1"), Decimal("0"), Decimal("0"))
    assert free.unit_price is not None and free.amount is not None
    assert support.quantity is None and support.unit_price is None and support.amount == Decimal("1000")
    assert isinstance(paper.amount, Decimal)
    total = db_scalar("SELECT value_numeric FROM extracted_fields WHERE document_id = :d AND name = 'totals.total'",
                      d=doc["id"])
    assert total == Decimal("2361.00")


def test_structured_rows_carry_the_documents_tenant(doc, demo_world):
    firm, client = db_all("SELECT firm_id, client_id FROM documents WHERE id = :d", d=doc["id"])[0]
    for t in TABLES:
        assert db_all(f"SELECT DISTINCT firm_id, client_id FROM {t} WHERE document_id = :d", d=doc["id"]) == [(firm, client)]


def test_export_includes_structured(doc, login_as):
    body = login_as("asha@ledgerline.demo").get(f"{doc['url']}/extraction").json()
    assert body["structured"]["fields"]["invoice_number"]["value"] == "API-77"
    assert body["document"]["searchable"] is False  # indexing is still a placeholder (Phase 5)


@pytest.mark.parametrize("email, expected", [
    ("asha@ledgerline.demo", 200),       # assigned accountant
    ("owner@ledgerline.demo", 200),      # firm owner
    ("accounts@juniper.demo", 200),      # the client's own user
    ("ravi@ledgerline.demo", 403),       # same firm, not assigned to Juniper
    ("omar@northstar.demo", 403),        # another firm
    ("owner@northstar.demo", 403),
])
@pytest.mark.parametrize("suffix", ["/structured", "/extraction"])
def test_structured_authorization(doc, login_as, email, expected, suffix):
    assert login_as(email).get(doc["url"] + suffix).status_code == expected


def test_structured_requires_a_session(doc, new_client):
    for suffix in ("/structured", "/extraction"):
        assert new_client().get(doc["url"] + suffix).status_code == 401


def test_structured_cannot_be_reached_through_another_client(doc, demo_world, login_as):
    """Ravi is assigned to Meridian: putting the Juniper document id under Meridian's URL is
    denied exactly like a document that does not exist."""
    ravi = login_as("ravi@ledgerline.demo")
    meridian = demo_world["clients"][MERIDIAN]
    swapped = ravi.get(f"/api/clients/{meridian}/documents/{doc['id']}/structured")
    missing = ravi.get(f"/api/clients/{meridian}/documents/00000000-0000-0000-0000-000000000000/structured")
    assert swapped.status_code == missing.status_code == 403 and swapped.json() == missing.json()


def test_structured_before_structuring_is_409(demo_world, login_as):
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    document_id = upload(asha, juniper, ("q.pdf", sample_invoice())).json()["results"][0]["document_id"]
    r = asha.get(f"/api/clients/{juniper}/documents/{document_id}/structured")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "STRUCTURING_NOT_COMPLETE"


def test_structure_stage_is_real_and_document_completes(doc, login_as):
    status = login_as("asha@ledgerline.demo").get(f"{doc['url']}/status").json()
    assert status["status"] == "READY"
    assert status["pipeline_placeholders"] == ["index"]  # only indexing is still a placeholder
    assert status["searchable"] is False
    stages = db_scalar("SELECT completed_stages FROM documents WHERE id = :d", d=doc["id"])
    assert stages == ["inspect", "extract", "structure", "index"]


# ------------------------------------------------------------------ idempotency and recovery


def _rerun_structure(document_id):
    from sqlalchemy import text

    from app.db import get_engine
    from app.jobs.stages import StageContext, structure_compute, structure_load, structure_write

    with get_engine().begin() as conn:
        d = conn.execute(text("SELECT id, firm_id, client_id, content_type FROM documents WHERE id = :d"),
                         {"d": document_id}).one()
        inputs = structure_load(conn, d)
        structure_write(conn, d, structure_compute(d, b"", StageContext(inputs=inputs)))


def test_structuring_twice_does_not_duplicate(doc):
    before_counts, before = counts(doc["id"]), snapshot(doc["id"])
    assert before_counts["line_items"] == 3 and before_counts["document_structures"] == 1
    _rerun_structure(doc["id"])
    _rerun_structure(doc["id"])
    assert counts(doc["id"]) == before_counts and snapshot(doc["id"]) == before


def test_partial_write_failure_rolls_back_and_retry_gives_the_same_state(demo_world, login_as, monkeypatch, doc):
    """The write crashes after inserting some rows on attempt 1: the transaction rolls back,
    the job retries, and the final rows equal a clean run's (the `doc` fixture)."""
    import app.structuring.store as store

    clean = snapshot(doc["id"])
    original = store.replace_structure
    calls = {"n": 0}

    def crash_once(conn, d, result, ms):
        calls["n"] += 1
        original(conn, d, result, ms)  # rows inserted inside the transaction...
        if calls["n"] == 1:
            raise RuntimeError("worker died mid-write")  # ...then the write fails

    monkeypatch.setattr(store, "replace_structure", crash_once)
    asha = login_as("asha@ledgerline.demo")
    cedar = demo_world["clients"]["Cedar Fulfilment"]  # same bytes, different client: separate document
    document_id = upload(asha, cedar, ("api-77.pdf", sample_invoice())).json()["results"][0]["document_id"]
    run_worker_until_idle()
    assert calls["n"] == 2
    assert db_scalar("SELECT attempts FROM jobs WHERE document_id = :d", d=document_id) == 2
    assert db_scalar("SELECT status FROM documents WHERE id = :d", d=document_id) == "READY"
    assert counts(document_id) == counts(doc["id"])
    strip = lambda snap: [[tuple(v for v in r) for r in part] for part in snap]  # noqa: E731
    assert strip(snapshot(document_id)) == strip(clean)


def test_structure_transient_fault_retries_then_succeeds(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True)
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, ("f.pdf", sample_invoice()), simulate_failure="structure:transient:1")
    document_id = r.json()["results"][0]["document_id"]
    run_worker_until_idle()
    assert db_scalar("SELECT status FROM documents WHERE id = :d", d=document_id) == "READY"
    assert counts(document_id)["document_structures"] == 1 and counts(document_id)["line_items"] == 3


def test_structure_permanent_failure_is_reported_as_extraction(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True)
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, ("p.pdf", sample_invoice()), simulate_failure="structure:permanent:1")
    document_id = r.json()["results"][0]["document_id"]
    run_worker_until_idle()
    row = db_all("SELECT status, failed_stage, completed_stages FROM documents WHERE id = :d", d=document_id)[0]
    assert (row.status, row.failed_stage) == ("FAILED", "EXTRACTION")
    assert row.completed_stages == ["inspect", "extract"]  # extraction output is kept; retry resumes at structure
    assert counts(document_id)["document_structures"] == 0


def test_ambiguous_document_is_ready_with_warnings_not_failed(demo_world, login_as):
    """No number, no date, no total, an unreadable amount: still READY, with review warnings."""
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    pdf = S.invoice_pdf([(50, 50, "INVOICE")], ["Description", "Qty", "Rate", "Amount"], [["Thing", "1", "5.00", "??"]])
    document_id = upload(asha, juniper, ("amb.pdf", pdf)).json()["results"][0]["document_id"]
    run_worker_until_idle()
    assert db_scalar("SELECT status FROM documents WHERE id = :d", d=document_id) == "READY"
    codes = {r.code for r in db_all("SELECT code FROM extraction_warnings WHERE document_id = :d", d=document_id)}
    assert {"FIELD_MISSING", "TOTAL_MISSING", "ITEMS_NEED_REVIEW"} <= codes
    assert db_scalar("SELECT needs_review FROM document_structures WHERE document_id = :d", d=document_id) is True
