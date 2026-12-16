"""Phase 5 through the real worker, database and API: indexing, READY-only and tenant-scoped
hybrid retrieval, grounded answers, citations and their authorization, follow-up isolation,
index_version and indexing idempotency. Synthetic documents only (no fixtures needed); the
answer provider is the deterministic extractive one (no API key)."""

import pytest

from tests import synthetic as S
from tests.conftest import db_all, db_scalar, run_worker_until_idle, upload

JUNIPER, MERIDIAN, CEDAR = "Juniper Transit", "Meridian Venue Works", "Cedar Fulfilment"
NOT_FOUND = "Not found in the indexed documents."
DEADLINE_Q = "What is the claim deadline for refrigerated perishable shipments that arrive late?"


def _doc_id(r):
    assert r.status_code in (200, 201, 202), r.text
    return r.json()["results"][0]["document_id"]


@pytest.fixture
def world(demo_world, login_as):
    asha, ravi = login_as("asha@ledgerline.demo"), login_as("ravi@ledgerline.demo")
    c = demo_world["clients"]
    ids = {
        "harbour": _doc_id(upload(asha, c[JUNIPER], ("harbour.pdf", S.party_block_invoice("Forge Makers Ltd")))),
        "agreement": _doc_id(upload(asha, c[CEDAR], ("agreement.pdf", S.logistics_agreement()))),
        # Meridian holds a similar invoice with a different seller and GSTIN
        "meridian": _doc_id(upload(ravi, c[MERIDIAN], ("other.pdf", S.party_block_invoice(
            "Forge Makers Ltd", seller="Quayside Fasteners", seller_gstin="27AAAAA0000A1Z5")))),
    }
    run_worker_until_idle()
    return {"c": c, "ids": ids, "asha": asha, "ravi": ravi}


def ask(client, client_id, question, **kw):
    return client.post(f"/api/clients/{client_id}/query", json={"question": question, **kw})


def cited_docs(body):
    return {c["document_id"] for c in body["citations"]}


# ------------------------------------------------------------------ indexing


def test_ready_documents_have_chunks_of_each_kind(world):
    kinds = dict(db_all("SELECT kind, count(*) FROM chunks WHERE document_id = :d GROUP BY kind", d=world["ids"]["harbour"]))
    assert kinds.get("fact_card", 0) >= 2 and kinds.get("table_row", 0) >= 1
    clauses = db_all("SELECT page_no, section_path, text FROM chunks WHERE document_id = :d AND kind = 'clause' "
                     "ORDER BY chunk_no", d=world["ids"]["agreement"])
    buried = [r for r in clauses if r.section_path == ["10. Special cargo", "10.2 Perishable claims"]]
    assert len(buried) == 1 and buried[0].page_no == 10 and "5" in buried[0].text
    # page furniture (running header / page footer) is not indexed as content
    assert not any("Page 3 of 12" in r.text or "CONFIDENTIAL TEST AGREEMENT" in r.text for r in clauses)
    row = db_all("SELECT firm_id, client_id, embed_model, vector_dims(embedding) AS dims, chunker_version "
                 "FROM chunks WHERE document_id = :d LIMIT 1", d=world["ids"]["agreement"])[0]
    assert row.dims == 384 and row.embed_model and row.chunker_version == "chunk/1"
    assert str(row.client_id) == world["c"][CEDAR]


def test_fact_cards_keep_parties_separate_and_carry_evidence(world):
    cards = {r.meta["role"]: r for r in db_all(
        "SELECT text, meta FROM chunks WHERE document_id = :d AND kind = 'fact_card' AND meta ? 'role'",
        d=world["ids"]["harbour"])}
    assert cards["seller"].meta["name"] == "Harbour Tools Ltd" and cards["seller"].meta["gstin"] == "29ABCDE1234F1Z5"
    assert cards["manufacturer"].meta["name"] == "Forge Makers Ltd" and cards["manufacturer"].meta.get("gstin") is None
    assert "29ABCDE1234F1Z5" not in cards["manufacturer"].text
    assert cards["seller"].meta["evidence"]  # page/line anchors of the source


def test_reindexing_replaces_chunks_and_a_failed_partial_write_leaves_no_trace(demo_world, login_as, monkeypatch):
    import app.indexing.store as store

    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    real = store.replace_chunks
    calls = {"n": 0}

    def write_then_crash(conn, doc, chunks, vectors, model):
        real(conn, doc, chunks, vectors, model)
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("worker died after writing half of the index")

    monkeypatch.setattr(store, "replace_chunks", write_then_crash)
    doc = _doc_id(upload(asha, juniper, ("x.pdf", S.party_block_invoice("Forge Makers Ltd"))))
    run_worker_until_idle()
    assert calls["n"] == 2  # failed once, retried automatically
    first = db_all("SELECT chunk_no, kind, text FROM chunks WHERE document_id = :d ORDER BY chunk_no", d=doc)
    assert db_scalar("SELECT status FROM documents WHERE id = :d", d=doc) == "READY"

    # running the index stage again yields the identical chunk set, no duplicates
    from sqlalchemy import text

    from app.db import get_engine
    from app.jobs.stages import StageContext, index_compute, index_load, index_write

    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT * FROM documents WHERE id = :d"), {"d": doc}).one()
        computed = index_compute(row, b"", StageContext(inputs=index_load(conn, row)))
        index_write(conn, row, computed)
        index_write(conn, row, computed)
        conn.commit()
    again = db_all("SELECT chunk_no, kind, text FROM chunks WHERE document_id = :d ORDER BY chunk_no", d=doc)
    assert again == first and len({r.chunk_no for r in again}) == len(again)


def test_index_version_moves_only_when_a_document_is_published(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    version = lambda: db_scalar("SELECT index_version FROM clients WHERE id = :c", c=juniper)  # noqa: E731
    v0 = version()
    upload(asha, juniper, ("a.pdf", S.party_block_invoice(None)))
    assert version() == v0  # upload alone does not change the index
    run_worker_until_idle()
    assert version() == v0 + 1
    upload(asha, juniper, ("b.pdf", S.party_block_invoice(None, seller="Other Seller Ltd")),
           simulate_failure="index:transient:3")
    run_worker_until_idle()  # indexing fails on every attempt -> FAILED, nothing published
    assert version() == v0 + 1
    r = asha.post(f"/api/clients/{juniper}/query", json={"question": "Who is the supplier?"}).json()
    assert r["index_version"] == v0 + 1


# ------------------------------------------------------------------ READY-only and scope


def test_only_ready_documents_are_searchable(demo_world, login_as, settings_override):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    a = _doc_id(upload(asha, juniper, ("a.pdf", S.party_block_invoice(None, seller="Alder Cutting Supplies"))))
    run_worker_until_idle()
    b = _doc_id(upload(asha, juniper, ("b.pdf", S.party_block_invoice(None, seller="Birchwood Saw Mills"))))
    q = "Who is the supplier on the invoice?"
    body = ask(asha, juniper, q).json()
    assert cited_docs(body) == {a}  # B is QUEUED: not searchable
    assert b not in {h["document_id"] for h in body["retrieval"]["ranked"]}
    run_worker_until_idle()
    body = ask(asha, juniper, q).json()
    assert {a, b} <= cited_docs(body)  # B became READY -> immediately searchable

    # a document leaving READY (e.g. reprocessing) disappears from search even though its chunks exist
    from sqlalchemy import text

    from app.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("UPDATE documents SET status = 'PROCESSING' WHERE id = :d"), {"d": b})
    assert db_scalar("SELECT count(*) FROM chunks WHERE document_id = :d", d=b) > 0
    assert cited_docs(ask(asha, juniper, q).json()) == {a}


def test_failed_indexing_keeps_older_documents_searchable(demo_world, login_as, settings_override):
    settings_override(enable_fault_injection=True)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    a = _doc_id(upload(asha, juniper, ("a.pdf", S.party_block_invoice(None, seller="Alder Cutting Supplies"))))
    run_worker_until_idle()
    b = _doc_id(upload(asha, juniper, ("b.pdf", S.party_block_invoice(None, seller="Birchwood Saw Mills")),
                       simulate_failure="index:transient:3"))
    run_worker_until_idle()
    st = asha.get(f"/api/clients/{juniper}/documents/{b}").json()
    assert st["status"] == "FAILED" and st["failed_stage"] == "INDEXING" and st["searchable"] is False
    body = ask(asha, juniper, "Who is the supplier on the invoice?").json()
    assert cited_docs(body) == {a}


def test_search_sql_is_scoped_to_firm_and_client(world):
    """Same seller block in two clients: a Juniper search never even ranks Meridian chunks."""
    from sqlalchemy import text

    from app.db import get_engine
    from app.retrieval.search import Scope, search

    c = world["c"]
    with get_engine().connect() as conn:
        firm = conn.execute(text("SELECT firm_id FROM clients WHERE id = :c"), {"c": c[JUNIPER]}).scalar_one()
        hits, trace = search(conn, Scope(firm, c[JUNIPER]), "Quayside Fasteners 27AAAAA0000A1Z5 torque wrench")
    docs = {h.document_id for h in hits} | {h["document_id"] for h in trace["ranked"]}
    assert docs and docs <= {world["ids"]["harbour"]}
    assert trace["candidates"]["keyword"] >= 1 and trace["candidates"]["vector"] >= 1
    # the Meridian GSTIN is in the index, just not in this scope
    assert db_scalar("SELECT count(*) FROM chunks WHERE text LIKE '%27AAAAA0000A1Z5%'") > 0
    with get_engine().connect() as conn:
        hits, _ = search(conn, Scope(firm, c[MERIDIAN]), "27AAAAA0000A1Z5")
    assert hits and hits[0].document_id == world["ids"]["meridian"] and "27AAAAA0000A1Z5" in hits[0].text


@pytest.mark.parametrize("email", ["ravi@ledgerline.demo", "owner@northstar.demo", "omar@northstar.demo"])
def test_unassigned_and_other_firm_users_cannot_query(world, login_as, email):
    r = ask(login_as(email), world["c"][JUNIPER], "Who is the supplier?")
    assert r.status_code == 403 and r.json()["detail"] == "Not found or access denied"


def test_query_requires_a_session_and_csrf_header(world, new_client):
    from fastapi.testclient import TestClient

    from app.main import app

    assert ask(new_client(), world["c"][JUNIPER], "Who is the supplier?").status_code == 401
    no_csrf = TestClient(app)
    no_csrf.cookies = world["asha"].cookies
    assert no_csrf.post(f"/api/clients/{world['c'][JUNIPER]}/query", json={"question": "x y z"}).status_code == 403


def test_document_filter_must_belong_to_the_authorized_client(world):
    asha, c, ids = world["asha"], world["c"], world["ids"]
    # another client's document id: same 403 as a nonexistent one
    r = ask(asha, c[JUNIPER], "Who is the supplier?", document_id=ids["meridian"])
    assert r.status_code == 403
    r = ask(asha, c[JUNIPER], "Who is the supplier?", document_id=ids["agreement"])  # Cedar doc under Juniper
    assert r.status_code == 403
    body = ask(asha, c[CEDAR], DEADLINE_Q, document_id=ids["agreement"]).json()
    assert cited_docs(body) == {ids["agreement"]} and body["document_id"] == ids["agreement"]


def test_document_filter_on_a_document_that_is_not_ready(world):
    asha, juniper = world["asha"], world["c"][JUNIPER]
    pending = _doc_id(upload(asha, juniper, ("p.pdf", S.party_block_invoice(None, seller="Pending Seller Ltd"))))
    r = ask(asha, juniper, "Who is the supplier?", document_id=pending)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "DOCUMENT_NOT_READY"


# ------------------------------------------------------------------ answers


def test_buried_clause_outranks_general_and_nearby_decoys(world):
    body = ask(world["asha"], world["c"][CEDAR], DEADLINE_Q).json()
    assert body["status"] == "answered"
    top = body["retrieval"]["ranked"][0]
    assert top["page_no"] == 10 and top["section"].endswith("10.2 Perishable claims")
    first = body["claims"][0]
    assert "within 5 business days" in first["text"] and "30 days" not in first["text"]
    cite = body["citations"][first["citations"][0] - 1]
    assert cite["page_no"] == 10 and cite["section"] == "10. Special cargo > 10.2 Perishable claims"
    assert cite["line_ids"] and cite["bbox"] and len(cite["bbox"]) == 4
    # the clause's own precedence sentence is quoted, so the 30-day rule is explained, not silently dropped
    assert any("replaces the general claims period" in c["text"] for c in body["claims"])
    # answer context is small: a handful of chunks, never the whole agreement
    assert len(body["retrieval"]["selected_evidence"]) <= 8 + 40


def test_party_question_names_the_manufacturer_without_borrowing_the_sellers_gstin(world):
    body = ask(world["asha"], world["c"][JUNIPER],
               "Who supplied the torque wrench, who manufactured it and what is the manufacturer's GSTIN?").json()
    assert body["status"] == "answered"
    assert "Harbour Tools Ltd" in body["answer"] and "Forge Makers Ltd" in body["answer"]
    manufacturer_lines = [c["text"] for c in body["claims"] if "Forge Makers" in c["text"]]
    assert manufacturer_lines and not any("29ABCDE1234F1Z5" in t for t in manufacturer_lines)
    assert "Not found in the indexed documents for part of the question" in body["answer"]
    assert "No GSTIN for manufacturer Forge Makers Ltd" in body["explanation"]


def test_manufacturer_gstin_alone_is_not_found(world):
    body = ask(world["asha"], world["c"][JUNIPER], "What is the GSTIN of the manufacturer?").json()
    assert body["status"] == "not_found" and body["answer"] == NOT_FOUND
    assert "29ABCDE1234F1Z5" not in str(body["answer"]) + str(body["claims"])


def test_seller_gstin_is_answered_and_cited(world):
    body = ask(world["asha"], world["c"][JUNIPER], "What GSTIN is listed for the supplier?").json()
    assert body["status"] == "answered" and "29ABCDE1234F1Z5" in body["answer"]
    assert body["citations"][0]["document_id"] == world["ids"]["harbour"]


@pytest.mark.parametrize("question", [
    "What is the bank account number of Harbour Tools Ltd?",
    "What is the payment due date for invoice HT-9001?",
    "What is the insurance policy number for the torque wrench?",
])
def test_absent_information_is_not_found(world, question):
    body = ask(world["asha"], world["c"][JUNIPER], question).json()
    assert body["status"] == "not_found" and body["answer"] == NOT_FOUND and body["citations"] == []


def test_unrelated_workspace_has_nothing_to_say(world):
    """Cedar has only the agreement: a question about invoices there is not answered from Juniper."""
    body = ask(world["asha"], world["c"][CEDAR], "What GSTIN is listed for the supplier?").json()
    assert body["status"] == "not_found" and body["answer"] == NOT_FOUND
    assert "29ABCDE1234F1Z5" not in str(body)


def test_answer_reports_provider_and_timings(world):
    body = ask(world["asha"], world["c"][CEDAR], DEADLINE_Q).json()
    assert body["provider"]["provider"] == "extractive" and body["provider"]["external_model_available"] is False
    assert set(body["timings_ms"]) == {"retrieval", "answer", "total"}
    status = world["asha"].get(f"/api/clients/{world['c'][CEDAR]}/answer-provider").json()
    assert status["provider"] == "extractive"


def test_trace_is_safe(world):
    body = ask(world["asha"], world["c"][CEDAR], DEADLINE_Q).json()
    flat = str(body["retrieval"])
    assert "embedding" not in flat and "vector(" not in flat
    for h in body["retrieval"]["ranked"]:
        assert set(h) == {"chunk_id", "document_id", "filename", "kind", "page_no", "section", "score", "ranks", "preview"}


# ------------------------------------------------------------------ citations


def test_citation_links_open_only_for_authorized_users(world, login_as):
    body = ask(world["asha"], world["c"][CEDAR], DEADLINE_Q).json()
    links = body["citations"][0]["links"]
    assert world["asha"].get(links["page_image"]).status_code == 200
    assert world["asha"].get(links["page"]).status_code == 200
    for email in ["ravi@ledgerline.demo", "omar@northstar.demo", "owner@northstar.demo"]:
        user = login_as(email)
        for url in links.values():
            assert user.get(url).status_code == 403, (email, url)
    # swapping the client id in a citation link does not reach the document
    swapped = links["page_image"].replace(world["c"][CEDAR], world["c"][JUNIPER])
    assert world["asha"].get(swapped).status_code == 403
    swapped = links["page_image"].replace(world["c"][CEDAR], world["c"][MERIDIAN])
    assert world["ravi"].get(swapped).status_code == 403


# ------------------------------------------------------------------ history / follow-ups


def test_follow_up_is_bound_to_user_and_client(world):
    asha, ravi, c = world["asha"], world["ravi"], world["c"]
    first = ask(asha, c[CEDAR], DEADLINE_Q).json()
    # the same user cannot carry a Cedar question into Juniper
    assert ask(asha, c[JUNIPER], "and what about it?", follow_up_to=first["query_id"]).status_code == 403
    # another user of the firm cannot use it either (and cannot see Cedar at all)
    meridian_q = ask(ravi, c[MERIDIAN], "Who is the supplier?").json()
    assert ask(asha, c[JUNIPER], "and?", follow_up_to=meridian_q["query_id"]).status_code == 403
    # inside Cedar it works, and only Cedar evidence is used
    follow = ask(asha, c[CEDAR], "Which section says so?", follow_up_to=first["query_id"]).json()
    assert follow["retrieval"]["follow_up_of_question"] == DEADLINE_Q
    assert cited_docs(follow) <= {world["ids"]["agreement"]}


def test_switching_clients_does_not_carry_evidence(world):
    asha, c = world["asha"], world["c"]
    cedar = ask(asha, c[CEDAR], DEADLINE_Q).json()
    juniper = ask(asha, c[JUNIPER], DEADLINE_Q).json()
    assert cited_docs(cedar) == {world["ids"]["agreement"]}
    assert world["ids"]["agreement"] not in cited_docs(juniper)
    assert world["ids"]["agreement"] not in {h["document_id"] for h in juniper["retrieval"]["ranked"]}


def test_history_lists_only_own_queries_in_this_client(world, login_as):
    asha, c = world["asha"], world["c"]
    ask(asha, c[CEDAR], DEADLINE_Q)
    ask(asha, c[JUNIPER], "Who is the supplier?")
    hist = asha.get(f"/api/clients/{c[CEDAR]}/queries").json()["queries"]
    assert [h["question"] for h in hist] == [DEADLINE_Q]
    owner = login_as("owner@ledgerline.demo")  # can see the client, but not Asha's questions
    assert owner.get(f"/api/clients/{c[CEDAR]}/queries").json()["queries"] == []
    assert login_as("ravi@ledgerline.demo").get(f"/api/clients/{c[CEDAR]}/queries").status_code == 403
