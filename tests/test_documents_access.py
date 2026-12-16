"""Tenant boundaries on upload, document detail, status, retry and original-file download."""

import uuid

import pytest

from tests.conftest import CORRUPT_PDF, db_scalar, make_pdf, run_worker_until_idle, upload

JUNIPER, MERIDIAN, OCR_LAB = "Juniper Transit", "Meridian Venue Works", "OCR and Recovery Lab"


@pytest.fixture
def juniper_doc(demo_world, login_as):
    """A FAILED Juniper document (so /retry has something to act on) plus a READY one."""
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, ("broken.pdf", CORRUPT_PDF), ("ok.pdf", make_pdf(["juniper secret"])))
    failed_id, ready_id = (x["document_id"] for x in r.json()["results"])
    run_worker_until_idle()
    return {"client": juniper, "failed": failed_id, "ready": ready_id}


def _routes(client_id, doc_id):
    base = f"/api/clients/{client_id}/documents/{doc_id}"
    return [("GET", base), ("GET", f"{base}/status"), ("GET", f"{base}/file"), ("POST", f"{base}/retry")]


@pytest.mark.parametrize("email", ["ravi@ledgerline.demo", "owner@northstar.demo", "omar@northstar.demo"])
def test_outsiders_are_denied_every_document_route(juniper_doc, login_as, email):
    c = login_as(email)
    for method, path in _routes(juniper_doc["client"], juniper_doc["ready"]):
        r = c.request(method, path)
        assert r.status_code == 403, (email, method, path, r.status_code)
        assert b"juniper secret" not in r.content
    assert c.get(f"/api/clients/{juniper_doc['client']}/documents").status_code == 403


@pytest.mark.parametrize("email", ["asha@ledgerline.demo", "owner@ledgerline.demo", "accounts@juniper.demo"])
def test_authorized_users_can_use_document_routes(juniper_doc, login_as, email):
    c = login_as(email)
    base = f"/api/clients/{juniper_doc['client']}/documents"
    assert c.get(f"{base}/{juniper_doc['ready']}").status_code == 200
    assert c.get(f"{base}/{juniper_doc['ready']}/status").json()["status"] == "READY"
    assert c.get(f"{base}/{juniper_doc['ready']}/file").status_code == 200
    assert {d["document_id"] for d in c.get(base).json()["documents"]} == {juniper_doc["ready"], juniper_doc["failed"]}


def test_swapping_in_an_authorized_client_id_does_not_reach_another_clients_document(juniper_doc, login_as):
    """Ravi is authorized for Meridian; pairing Meridian's ID with a Juniper document ID must fail."""
    ravi = login_as("ravi@ledgerline.demo")
    meridian = ravi.get("/api/auth/me")  # sanity: ravi is logged in
    assert meridian.status_code == 200
    from tests.conftest import db_scalar as q

    meridian_id = q("SELECT id::text FROM clients WHERE name = :n", n=MERIDIAN)
    for method, path in _routes(meridian_id, juniper_doc["ready"]):
        assert ravi.request(method, path).status_code == 403, path


def test_unknown_and_forbidden_documents_look_identical(juniper_doc, login_as):
    asha = login_as("asha@ledgerline.demo")
    missing = asha.get(f"/api/clients/{juniper_doc['client']}/documents/{uuid.uuid4()}")
    ravi = login_as("ravi@ledgerline.demo")
    forbidden = ravi.get(f"/api/clients/{juniper_doc['client']}/documents/{juniper_doc['ready']}")
    assert missing.status_code == forbidden.status_code == 403
    assert missing.json() == forbidden.json()


def test_upload_is_authorized_before_anything_is_stored(demo_world, login_as, new_client):
    juniper = demo_world["clients"][JUNIPER]
    assert upload(login_as("ravi@ledgerline.demo"), juniper, ("x.pdf", make_pdf())).status_code == 403
    assert upload(login_as("owner@northstar.demo"), juniper, ("x.pdf", make_pdf())).status_code == 403
    assert upload(new_client(), juniper, ("x.pdf", make_pdf())).status_code == 401
    assert db_scalar("SELECT count(*) FROM documents") == 0
    assert db_scalar("SELECT count(*) FROM upload_events") == 0


def test_document_firm_comes_from_the_authorized_context(demo_world, login_as):
    """Extra form fields such as firm_id/client_id are ignored."""
    juniper = demo_world["clients"][JUNIPER]
    asha = login_as("asha@ledgerline.demo")
    r = asha.post(
        f"/api/clients/{juniper}/documents",
        files=[("files", ("a.pdf", make_pdf(), "application/pdf"))],
        data={"firm_id": demo_world["firms"]["Northstar Tax & Advisory"], "client_id": demo_world["clients"][OCR_LAB]},
    )
    doc_id = r.json()["results"][0]["document_id"]
    row = db_scalar("SELECT firm_id::text || '/' || client_id::text FROM documents WHERE id = :d", d=doc_id)
    assert row == f"{demo_world['firms']['Ledgerline Associates']}/{juniper}"


def test_original_file_download_returns_exact_bytes_safely(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    pdf = make_pdf(["download me"])
    doc_id = upload(asha, juniper, ('weird "name".pdf', pdf)).json()["results"][0]["document_id"]
    r = asha.get(f"/api/clients/{juniper}/documents/{doc_id}/file")
    assert r.content == pdf
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("attachment;")
