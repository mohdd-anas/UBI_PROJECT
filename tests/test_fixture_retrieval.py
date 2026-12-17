"""Phase 5 evaluation on the supplied UBI fixtures: the official example questions, asked
through the real upload -> worker -> index -> /query path with the deterministic answer
provider. Skipped when the fixtures are absent (they are not committed). Expected values
live ONLY here; retrieval and answering code has no knowledge of these documents."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import TEST_PASSWORD, run_worker_until_idle
from tests.test_fixture_extraction import FIXTURES

pytestmark = pytest.mark.skipif(not FIXTURES.is_dir(), reason="supplied fixtures not present (set FIXTURES_DIR)")
NOT_FOUND = "Not found in the indexed documents."
FOLDERS = {"Juniper Transit": "01_Juniper_Transit", "Meridian Venue Works": "02_Meridian_Venue_Works",
           "Cedar Fulfilment": "03_Cedar_Fulfilment"}


@pytest.fixture(scope="module")
def corpus():
    from app.db import get_engine
    from app.main import app
    from app.seed import seed

    with get_engine().begin() as conn:
        conn.execute(text("TRUNCATE firms, users, invites, sessions RESTART IDENTITY CASCADE"))
        seed(conn, TEST_PASSWORD)
        clients = {r.name: str(r.id) for r in conn.execute(text("SELECT id, name FROM clients"))}
    owner = TestClient(app, headers={"x-practicedesk-csrf": "1"})
    assert owner.post("/api/auth/login", json={"email": "owner@ledgerline.demo", "password": TEST_PASSWORD}).status_code == 200
    docs = {}
    for name, folder in FOLDERS.items():
        for f in sorted((FIXTURES / folder).iterdir()):
            r = owner.post(f"/api/clients/{clients[name]}/documents",
                           files=[("files", (f.name, f.read_bytes(), "application/octet-stream"))])
            docs[f.name] = r.json()["results"][0]["document_id"]
    run_worker_until_idle()
    return {"owner": owner, "clients": clients, "docs": docs}


def ask(corpus, client, question):
    r = corpus["owner"].post(f"/api/clients/{corpus['clients'][client]}/query", json={"question": question})
    assert r.status_code == 200, r.text
    return r.json()


def cites(body, claim_text_part):
    claim = next(c for c in body["claims"] if claim_text_part in c["text"])
    return {body["citations"][n - 1]["filename"] for n in claim["citations"]}


def test_all_fixture_documents_are_ready_and_indexed(corpus):
    from tests.conftest import db_all

    rows = db_all("SELECT d.filename, d.status, count(c.id) AS n FROM documents d LEFT JOIN chunks c ON c.document_id = d.id "
                  "GROUP BY d.filename, d.status")
    assert all(r.status == "READY" and r.n > 0 for r in rows), rows
    assert len(rows) == 10


def test_juniper_suppliers_each_cited_from_their_own_invoice(corpus):
    body = ask(corpus, "Juniper Transit", "Who supplied our steel stock, timber and safety shoes?")
    assert body["status"] == "answered"
    assert cites(body, "Northforge Steelworks") == {"01_steel_tax_invoice.pdf"}
    assert cites(body, "Cedarline Timber Company") == {"02_timber_handwritten_scan.pdf"}
    assert cites(body, "Dockstep Industrial Footwear") == {"03_safety_footwear_invoice.pdf"}
    assert "Lockstep" not in body["answer"]  # the footwear manufacturer is not a supplier


def test_juniper_timber_supplier_gstin_is_reported_as_read_and_flagged(corpus):
    body = ask(corpus, "Juniper Transit", "What GSTIN is listed for the timber supplier?")
    assert body["status"] == "answered" and len(body["claims"]) == 1
    assert "Cedarline Timber Company" in body["answer"]
    assert "needs review" in body["answer"]  # the OCR value fails the format check; it is not corrected
    assert body["citations"][0]["filename"] == "02_timber_handwritten_scan.pdf" and body["citations"][0]["page_no"] == 1


def test_juniper_official_two_part_question(corpus):
    """The brief's exact Juniper question: three suppliers, then the timber supplier's GSTIN only."""
    body = ask(corpus, "Juniper Transit", "Who supplied our steel stock, timber and safety shoes? "
                                          "What GSTIN is listed for the timber supplier?")
    assert body["status"] == "answered"
    suppliers = [c for c in body["claims"] if c["text"].startswith("Supplier (seller):")]
    assert {s["text"].split(":")[1].split("(")[0].strip() for s in suppliers} == {
        "Northforge Steelworks", "Cedarline Timber Company", "Dockstep Industrial Footwear"}
    assert cites(body, "Supplier (seller): Cedarline Timber Company") == {"02_timber_handwritten_scan.pdf"}
    gstin = [c for c in body["claims"] if "GSTIN" in c["text"]]
    assert len(gstin) == 1 and "Cedarline Timber Company" in gstin[0]["text"] and "needs review" in gstin[0]["text"]
    assert "Lockstep" not in body["answer"]


def test_meridian_supplier_manufacturer_and_registration_are_kept_apart(corpus):
    body = ask(corpus, "Meridian Venue Works",
               "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?")
    assert body["status"] == "answered"
    assert "Supplier (seller): Rivetlane Metals Distribution" in body["answer"]
    assert "Manufacturer: Arcbeam Rolling Works" in body["answer"]
    reg = next(c for c in body["claims"] if "registration record" in c["text"])
    assert "03_manufacturer_registration_scan.pdf" in cites(body, "registration record")
    assert "prints no GSTIN" in reg["text"]
    seller_gstins = {c["quote"].split("GSTIN: ")[1][:15] for c in body["citations"]
                     if c["quote"].startswith("Seller") and "GSTIN: " in c["quote"]}
    assert seller_gstins and not any(g in reg["text"] for g in seller_gstins)  # distributor GSTIN never transferred


def test_cedar_buried_clause_outranks_decoys(corpus):
    body = ask(corpus, "Cedar Fulfilment", "What is the claim deadline for a delayed temperature-controlled shipment?")
    assert body["status"] == "answered"
    top = body["retrieval"]["ranked"][0]
    assert top["filename"] == "02_vendor_agreement_24_pages.pdf" and top["page_no"] == 13
    assert "within 14 calendar days" in body["claims"][0]["text"]
    c = body["citations"][0]
    assert c["page_no"] == 13 and "13.2" in c["section"] and "Schedule C" in c["section"]
    assert any("overrides the standard shipment deadline" in cl["text"] for cl in body["claims"])


def test_cedar_notice_does_not_state_the_deadline(corpus):
    body = ask(corpus, "Cedar Fulfilment",
               "What is the claim deadline for a delayed temperature-controlled shipment? "
               "Does the service notice state a different deadline, or does the agreement supply it?")
    assert body["status"] == "answered"
    assert "14 calendar days" in body["answer"]
    assert cites(body, "does not change or state the filing deadline") == {"01_cold_chain_service_notice.pdf"}
    assert cites(body, "14 calendar days") == {"02_vendor_agreement_24_pages.pdf"}


@pytest.mark.parametrize("client,question", [
    ("Cedar Fulfilment", "What is the insurance policy number for shipment TC-7713?"),
    ("Juniper Transit", "What is the bank account number of Northforge Steelworks?"),
    ("Juniper Transit", "What is the GSTIN of the manufacturer of the safety shoes?"),
    ("Juniper Transit", "Who is the CEO of Northforge Steelworks?"),
    ("Meridian Venue Works", "Who is the director of Rivetlane Metals Distribution?"),
])
def test_unanswerable_questions(corpus, client, question):
    body = ask(corpus, client, question)
    assert body["status"] == "not_found" and body["answer"] == NOT_FOUND
