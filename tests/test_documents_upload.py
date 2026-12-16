"""Upload validation, batch behaviour and SHA-256 deduplication."""

import hashlib

from tests.conftest import CORRUPT_PDF, db_scalar, make_image, make_pdf, upload

JUNIPER, MERIDIAN = "Juniper Transit", "Meridian Venue Works"


def _one(r):
    body = r.json()
    assert len(body["results"]) == 1, body
    return body["results"][0]


def test_valid_upload_returns_stable_ids_immediately_without_processing(demo_world, login_as):
    asha = login_as("asha@ledgerline.demo")
    pdf = make_pdf()
    r = upload(asha, demo_world["clients"][JUNIPER], ("invoice.pdf", pdf))
    assert r.status_code == 202, r.text
    res = _one(r)
    assert res["outcome"] == "created" and res["status"] == "QUEUED" and res["duplicate"] is False
    assert res["document_id"] and res["job_id"]
    assert res["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert res["content_type"] == "application/pdf"
    # Nothing was processed in the request: no pages yet, job still queued, zero attempts.
    assert db_scalar("SELECT count(*) FROM document_pages") == 0
    assert db_scalar("SELECT status || ':' || attempts FROM jobs WHERE id = :j", j=res["job_id"]) == "queued:0"
    status = asha.get(f"/api/clients/{demo_world['clients'][JUNIPER]}/documents/{res['document_id']}/status")
    assert status.json()["status"] == "QUEUED"


def test_batch_upload_of_pdf_png_jpeg(demo_world, login_as):
    r = upload(
        login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER],
        ("a.pdf", make_pdf()), ("b.png", make_image("PNG")), ("c.jpg", make_image("JPEG")),
    )
    assert r.status_code == 202
    assert r.json()["summary"] == {"created": 3, "duplicate": 0, "rejected": 0}
    assert [x["content_type"] for x in r.json()["results"]] == ["application/pdf", "image/png", "image/jpeg"]


def test_type_is_detected_from_bytes_not_extension(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    disguised_png = _one(upload(asha, juniper, ("looks-like.pdf", make_image("PNG"))))
    assert disguised_png["content_type"] == "image/png"

    r = upload(asha, juniper, ("notes.pdf", b"just some text, not a pdf"))
    assert r.status_code == 415 and _one(r)["reason"] == "UNSUPPORTED_TYPE"
    r = upload(asha, juniper, ("payload.png", b"MZ\x90\x00 executable bytes"))
    assert r.status_code == 415

    r = upload(asha, juniper, ("empty.pdf", b""))
    assert r.status_code == 422 and _one(r)["reason"] == "EMPTY_FILE"


def test_damaged_pdf_is_accepted_then_fails_in_background_not_in_request(demo_world, login_as):
    """It has a valid PDF header, so it passes type sniffing; opening it is the worker's job."""
    r = upload(login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER], ("broken.pdf", CORRUPT_PDF))
    assert r.status_code == 202 and _one(r)["status"] == "QUEUED"


def test_size_and_count_limits(demo_world, login_as, settings_override):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    settings_override(max_upload_bytes=2000)
    r = upload(asha, juniper, ("big.png", make_image("PNG", size=(800, 800), color=(1, 2, 3)) + b"\0" * 5000))
    assert r.status_code == 413 and _one(r)["reason"] == "FILE_TOO_LARGE"

    settings_override(max_upload_bytes=20 * 1024 * 1024, max_files_per_upload=2)
    r = upload(asha, juniper, *[(f"{i}.png", make_image(color=(i, i, i))) for i in range(3)])
    assert r.status_code == 413


def test_workspace_pdf_limit(demo_world, login_as, settings_override):
    settings_override(max_pdfs_per_client=2)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, *[(f"{i}.pdf", make_pdf([f"doc {i}"])) for i in range(3)])
    assert r.status_code == 202
    assert [x["outcome"] for x in r.json()["results"]] == ["created", "created", "rejected"]
    assert r.json()["results"][2]["reason"] == "PDF_LIMIT_REACHED"
    # Images are still accepted; the limit is on PDFs.
    assert upload(asha, juniper, ("scan.png", make_image())).status_code == 202


def test_partial_batch_reports_each_file(demo_world, login_as):
    r = upload(
        login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER],
        ("good.pdf", make_pdf()), ("bad.txt", b"hello"),
    )
    assert r.status_code == 202
    assert [x["outcome"] for x in r.json()["results"]] == ["created", "rejected"]


def test_malformed_requests(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    assert asha.post(f"/api/clients/{juniper}/documents", json={"files": []}).status_code == 415
    assert asha.post(f"/api/clients/{juniper}/documents", data={"other": "x"}, files=[("nope", ("a.pdf", b"x"))]).status_code == 422


def test_fault_injection_is_refused_when_disabled(demo_world, login_as):
    r = upload(login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER], ("a.pdf", make_pdf()),
               simulate_failure="index:transient:1")
    assert r.status_code == 400


# ---------------------------------------------------------------- deduplication


def test_same_bytes_same_client_returns_existing_document_and_no_new_job(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    pdf = make_pdf(["steel invoice"])
    first = _one(upload(asha, juniper, ("steel.pdf", pdf)))
    again = upload(asha, juniper, ("steel.pdf", pdf))
    assert again.status_code == 200
    dup = _one(again)
    assert dup["outcome"] == "duplicate" and dup["duplicate"] is True
    assert dup["document_id"] == first["document_id"] and dup["job_id"] == first["job_id"]
    assert dup["reason"] == "SAME_BYTES_IN_WORKSPACE"
    assert db_scalar("SELECT count(*) FROM documents WHERE client_id = :c", c=juniper) == 1
    assert db_scalar("SELECT count(*) FROM jobs WHERE client_id = :c", c=juniper) == 1


def test_different_filename_identical_bytes_is_a_duplicate(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    pdf = make_pdf(["timber invoice"])
    first = _one(upload(asha, juniper, ("timber.pdf", pdf)))
    dup = _one(upload(asha, juniper, ("renamed-copy (1).pdf", pdf)))
    assert dup["outcome"] == "duplicate" and dup["document_id"] == first["document_id"]
    assert dup["duplicate_of_filename"] == "timber.pdf"


def test_same_filename_different_bytes_is_a_new_document(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    a = _one(upload(asha, juniper, ("invoice.pdf", make_pdf(["version A"]))))
    b = _one(upload(asha, juniper, ("invoice.pdf", make_pdf(["version B"]))))
    assert b["outcome"] == "created" and b["document_id"] != a["document_id"]
    assert a["sha256"] != b["sha256"]


def test_same_bytes_in_a_different_client_is_a_separate_document(demo_world, login_as):
    owner = login_as("owner@ledgerline.demo")
    pdf = make_pdf(["shared supplier template"])
    j = _one(upload(owner, demo_world["clients"][JUNIPER], ("x.pdf", pdf)))
    m = _one(upload(owner, demo_world["clients"][MERIDIAN], ("x.pdf", pdf)))
    assert j["outcome"] == m["outcome"] == "created"
    assert j["document_id"] != m["document_id"] and j["sha256"] == m["sha256"]


def test_duplicate_inside_one_batch(demo_world, login_as):
    pdf = make_pdf(["batch dup"])
    r = upload(login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER], ("1.pdf", pdf), ("2.pdf", pdf))
    outcomes = r.json()["results"]
    assert [x["outcome"] for x in outcomes] == ["created", "duplicate"]
    assert outcomes[0]["document_id"] == outcomes[1]["document_id"]


def test_every_upload_attempt_is_audited(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    pdf = make_pdf()
    upload(asha, juniper, ("a.pdf", pdf), ("a-again.pdf", pdf), ("bad.txt", b"x"))
    rows = db_scalar("SELECT string_agg(outcome, ',' ORDER BY id) FROM upload_events WHERE client_id = :c", c=juniper)
    assert rows == "created,duplicate,rejected"
