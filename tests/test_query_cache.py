"""Phase 6: repeat-query reuse. Real API, worker and database; deterministic answerer.
Shows MISS -> HIT, what changes the cache identity, invalidation by index_version (no stale
evidence), TTL, the per-client size bound, BYPASS, and that authorization runs before any
cache lookup."""

from types import SimpleNamespace

import pytest

from tests import synthetic as S
from tests.conftest import db_all, db_scalar, run_worker_until_idle, upload
from tests.test_query_api import CEDAR, DEADLINE_Q, JUNIPER, MERIDIAN, NOT_FOUND, _doc_id, ask, cited_docs

SUPPLIER_GSTIN_Q = "What GSTIN is listed for the supplier?"


def cache(body):
    return body["cache"]["status"]


def rows(client_id):
    return db_scalar("SELECT count(*) FROM query_cache WHERE client_id = :c", c=client_id)


# ------------------------------------------------------------------ reuse and identity


def test_repeat_question_is_a_hit_with_the_same_answer_and_citations(world):
    asha, cedar = world["asha"], world["c"][CEDAR]
    first = ask(asha, cedar, DEADLINE_Q).json()
    again = ask(asha, cedar, DEADLINE_Q).json()
    assert cache(first) == "MISS" and first["cache"]["stored"] is True
    assert cache(again) == "HIT"
    for k in ("status", "answer", "claims", "citations", "index_version"):
        assert again[k] == first[k], k
    assert again["timings_ms"]["retrieval"] == 0 and again["timings_ms"]["original"] == first["timings_ms"]
    assert again["cache"]["cached_at"] == first["cache"]["cached_at"]
    assert again["query_id"] != first["query_id"]  # still recorded in the user's history
    # contract: no hashes or cached internals beyond a short key prefix
    assert set(again["cache"]) == {"status", "index_version", "key_prefix", "ttl_seconds", "cached_at", "expires_at"}
    assert len(again["cache"]["key_prefix"]) == 12


def test_case_whitespace_and_trailing_punctuation_are_normalised(world):
    asha, cedar = world["asha"], world["c"][CEDAR]
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "MISS"
    variant = "  " + DEADLINE_Q.upper().replace(" ", "   ").rstrip("?") + " ?! "
    assert cache(ask(asha, cedar, variant).json()) == "HIT"
    assert cache(ask(asha, cedar, DEADLINE_Q.replace("late", "delayed")).json()) == "MISS"  # different question


def test_same_question_in_another_client_does_not_hit(world, login_as):
    asha, c = world["asha"], world["c"]
    assert cache(ask(asha, c[CEDAR], SUPPLIER_GSTIN_Q).json()) == "MISS"
    juniper = ask(asha, c[JUNIPER], SUPPLIER_GSTIN_Q).json()
    assert cache(juniper) == "MISS" and "29ABCDE1234F1Z5" in juniper["answer"]
    meridian = ask(world["ravi"], c[MERIDIAN], SUPPLIER_GSTIN_Q).json()
    assert cache(meridian) == "MISS" and "27AAAAA0000A1Z5" in meridian["answer"]
    omar = login_as("omar@northstar.demo")
    lab = world["c"]["OCR and Recovery Lab"]
    assert cache(ask(omar, lab, SUPPLIER_GSTIN_Q).json()) == "MISS"  # other firm, own (empty) workspace
    # every row keeps its own firm/client scope
    scopes = db_all("SELECT DISTINCT firm_id, client_id FROM query_cache")
    assert len(scopes) == 4


def test_lookup_checks_firm_and_client_columns_not_only_the_hash(world, demo_world):
    """Even presented with another tenant's exact key, lookup returns nothing."""
    from sqlalchemy import text

    from app.db import get_engine
    from app.retrieval.cache import lookup

    asha, c = world["asha"], world["c"]
    ask(asha, c[JUNIPER], SUPPLIER_GSTIN_Q)
    key, version = db_all("SELECT cache_key, index_version FROM query_cache WHERE client_id = :c", c=c[JUNIPER])[0]
    with get_engine().connect() as conn:
        firm_of = lambda cid: conn.execute(text("SELECT firm_id FROM clients WHERE id = :c"), {"c": cid}).scalar_one()  # noqa: E731
        other_firm = SimpleNamespace(firm_id=firm_of(c["OCR and Recovery Lab"]), client_id=c["OCR and Recovery Lab"])
        other_client = SimpleNamespace(firm_id=firm_of(c[CEDAR]), client_id=c[CEDAR])
        same = SimpleNamespace(firm_id=firm_of(c[JUNIPER]), client_id=c[JUNIPER])
        assert lookup(conn, other_firm, key, version) is None
        assert lookup(conn, other_client, key, version) is None
        assert lookup(conn, same, key, version) is not None
        conn.rollback()


def test_document_filter_is_part_of_the_identity(world):
    asha, cedar, ids = world["asha"], world["c"][CEDAR], world["ids"]
    other = _doc_id(upload(asha, cedar, ("notes.pdf", S.party_block_invoice(None, seller="Cedar Notes Ltd"))))
    run_worker_until_idle()
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "MISS"  # whole workspace
    one = ask(asha, cedar, DEADLINE_Q, document_id=ids["agreement"]).json()
    assert cache(one) == "MISS" and cited_docs(one) == {ids["agreement"]}
    assert cache(ask(asha, cedar, DEADLINE_Q, document_id=ids["agreement"]).json()) == "HIT"
    assert cache(ask(asha, cedar, DEADLINE_Q, document_id=other).json()) == "MISS"  # another document
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "HIT"  # workspace entry is separate


@pytest.mark.parametrize("change", [
    {"retrieval_version": "hybrid-rrf/2"},
    {"answer_version": "extractive/2+grounding/1"},
    {"embed_model": "some/other-embedding-model"},
])
def test_version_changes_bypass_earlier_entries(world, settings_override, change):
    asha, cedar = world["asha"], world["c"][CEDAR]
    first = ask(asha, cedar, DEADLINE_Q).json()
    assert cache(first) == "MISS"
    settings_override(**change)
    changed = ask(asha, cedar, DEADLINE_Q).json()
    assert cache(changed) == "MISS" and changed["cache"]["key_prefix"] != first["cache"]["key_prefix"]
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "HIT"


def test_chunker_and_answer_provider_versions_change_the_key(world, monkeypatch):
    import app.retrieval.cache as cache_mod
    from app.llm.answer import ExtractiveAnswerProvider

    asha, cedar = world["asha"], world["c"][CEDAR]
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "MISS"
    monkeypatch.setattr(cache_mod, "CHUNKER_VERSION", "chunk/2")
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "MISS"

    class OtherModel(ExtractiveAnswerProvider):
        model = "another-model-id"

    monkeypatch.setattr("app.llm.answer.get_answer_provider", lambda: OtherModel())
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "MISS"


def test_cache_key_covers_every_identity_field():
    from app.retrieval.cache import cache_key

    v = {"retrieval": "r1", "chunker": "c1", "embedding": "e1", "answer_provider": "p:m", "answer": "a1"}
    base = ("f", "c", 1, "q", None, v)
    k = cache_key(*base)
    assert k == cache_key(*base) and len(k) == 64
    variants = [("f2", "c", 1, "q", None, v), ("f", "c2", 1, "q", None, v), ("f", "c", 2, "q", None, v),
                ("f", "c", 1, "q2", None, v), ("f", "c", 1, "q", "doc", v)]
    variants += [("f", "c", 1, "q", None, {**v, name: "changed"}) for name in v]
    assert len({k} | {cache_key(*x) for x in variants}) == 1 + len(variants)


# ------------------------------------------------------------------ invalidation


def test_new_ready_document_invalidates_and_no_stale_evidence_is_served(world):
    asha, juniper, ids = world["asha"], world["c"][JUNIPER], world["ids"]
    q = "Who is the supplier?"
    first = ask(asha, juniper, q).json()
    assert cache(first) == "MISS" and cache(ask(asha, juniper, q).json()) == "HIT"
    new = _doc_id(upload(asha, juniper, ("birch.pdf", S.party_block_invoice(None, seller="Birchwood Saw Mills"))))
    # still processing: index_version unchanged, the cached answer is still current
    assert cache(ask(asha, juniper, q).json()) == "HIT"
    run_worker_until_idle()
    after = ask(asha, juniper, q).json()
    assert after["index_version"] == first["index_version"] + 1
    assert cache(after) == "MISS" and new in cited_docs(after) and "Birchwood Saw Mills" in after["answer"]
    assert cache(ask(asha, juniper, q).json()) == "HIT"
    # the old row was removed by cleanup on the new write (it was unreachable anyway)
    assert db_scalar("SELECT count(*) FROM query_cache WHERE client_id = :c AND index_version = :v",
                     c=juniper, v=first["index_version"]) == 0
    assert ids["harbour"] in cited_docs(after)


def test_not_found_is_cached_until_a_relevant_document_is_published(world):
    asha, cedar = world["asha"], world["c"][CEDAR]
    first = ask(asha, cedar, SUPPLIER_GSTIN_Q).json()
    assert (first["status"], cache(first), first["answer"]) == ("not_found", "MISS", NOT_FOUND)
    again = ask(asha, cedar, SUPPLIER_GSTIN_Q).json()
    assert (again["status"], cache(again)) == ("not_found", "HIT")
    upload(asha, cedar, ("hauler.pdf", S.party_block_invoice(None, seller="Coldline Hauliers", seller_gstin="07CCCCC2222C1Z5")))
    run_worker_until_idle()
    now = ask(asha, cedar, SUPPLIER_GSTIN_Q).json()
    assert cache(now) == "MISS" and now["status"] == "answered" and "07CCCCC2222C1Z5" in now["answer"]


def test_failed_document_does_not_invalidate(world, settings_override):
    settings_override(enable_fault_injection=True)
    asha, juniper = world["asha"], world["c"][JUNIPER]
    assert cache(ask(asha, juniper, "Who is the supplier?").json()) == "MISS"
    upload(asha, juniper, ("bad.pdf", S.party_block_invoice(None, seller="Never Indexed Ltd")),
           simulate_failure="index:transient:3")
    run_worker_until_idle()
    hit = ask(asha, juniper, "Who is the supplier?").json()
    assert cache(hit) == "HIT" and "Never Indexed" not in hit["answer"]


def test_answer_computed_while_the_index_changed_is_not_stored(world, monkeypatch):
    import app.retrieval.service as service
    from sqlalchemy import text

    from app.db import get_engine

    asha, juniper = world["asha"], world["c"][JUNIPER]
    real = service.ask

    def ask_while_a_document_is_published(*a, **kw):
        result = real(*a, **kw)
        with get_engine().begin() as other:
            other.execute(text("UPDATE clients SET index_version = index_version + 1 WHERE id = :c"), {"c": juniper})
        return result

    monkeypatch.setattr(service, "ask", ask_while_a_document_is_published)
    body = ask(asha, juniper, "Who is the supplier?").json()
    assert cache(body) == "MISS" and body["cache"]["stored"] is False
    assert rows(juniper) == 0


# ------------------------------------------------------------------ bounds


def test_expired_entries_do_not_hit(world, settings_override):
    asha, cedar = world["asha"], world["c"][CEDAR]
    first = ask(asha, cedar, DEADLINE_Q).json()
    from datetime import datetime

    ttl = (datetime.fromisoformat(first["cache"]["expires_at"]) - datetime.fromisoformat(first["cache"]["cached_at"]))
    assert ttl.total_seconds() == 24 * 3600
    from sqlalchemy import text

    from app.db import get_engine

    with get_engine().begin() as conn:  # time passes: the entry is now past its expiry
        conn.execute(text("UPDATE query_cache SET expires_at = now() - interval '1 second' WHERE client_id = :c"),
                     {"c": cedar})
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "MISS"
    assert rows(cedar) == 1  # the expired row was replaced, not duplicated
    settings_override(query_cache_ttl_seconds=0)  # entries that expire immediately never hit
    assert cache(ask(asha, cedar, "What is the claim deadline for ordinary late delivery?").json()) == "MISS"
    assert cache(ask(asha, cedar, "What is the claim deadline for ordinary late delivery?").json()) == "MISS"


def test_size_bound_keeps_the_most_recently_used_entries(world, settings_override):
    settings_override(query_cache_max_per_client=3)
    asha, cedar = world["asha"], world["c"][CEDAR]
    qs = [f"What does section {n} of the agreement cover?" for n in (2, 3, 4, 5)]
    for q in qs[:3]:
        assert cache(ask(asha, cedar, q).json()) == "MISS"
    assert cache(ask(asha, cedar, qs[0]).json()) == "HIT"  # q0 is now the most recently used
    assert cache(ask(asha, cedar, qs[3]).json()) == "MISS"  # 4th entry evicts the least recently used (q1)
    assert rows(cedar) == 3
    assert cache(ask(asha, cedar, qs[0]).json()) == "HIT"
    assert cache(ask(asha, cedar, qs[2]).json()) == "HIT"
    assert cache(ask(asha, cedar, qs[1]).json()) == "MISS"


def test_cleanup_is_per_client(world, settings_override):
    settings_override(query_cache_max_per_client=1)
    asha, c = world["asha"], world["c"]
    ask(asha, c[JUNIPER], "Who is the supplier?")
    ask(asha, c[CEDAR], DEADLINE_Q)
    ask(asha, c[CEDAR], SUPPLIER_GSTIN_Q)
    assert rows(c[JUNIPER]) == 1 and rows(c[CEDAR]) == 1


# ------------------------------------------------------------------ bypass


def test_no_cache_recomputes_and_refreshes_the_entry(world):
    asha, cedar = world["asha"], world["c"][CEDAR]
    first = ask(asha, cedar, DEADLINE_Q).json()
    bypass = ask(asha, cedar, DEADLINE_Q, no_cache=True).json()
    assert cache(bypass) == "BYPASS" and bypass["timings_ms"]["retrieval"] > 0 and bypass["cache"]["stored"] is True
    assert bypass["answer"] == first["answer"]
    after = ask(asha, cedar, DEADLINE_Q).json()
    assert cache(after) == "HIT" and after["cache"]["cached_at"] == bypass["cache"]["cached_at"] > first["cache"]["cached_at"]
    assert rows(cedar) == 1


def test_disabled_cache_reports_bypass_and_stores_nothing(world, settings_override):
    settings_override(query_cache_enabled=False)
    asha, cedar = world["asha"], world["c"][CEDAR]
    for _ in range(2):
        body = ask(asha, cedar, DEADLINE_Q).json()
        assert cache(body) == "BYPASS" and body["cache"]["reason"] == "cache disabled by configuration"
    assert rows(cedar) == 0


# ------------------------------------------------------------------ authorization comes first


@pytest.mark.parametrize("email", ["ravi@ledgerline.demo", "omar@northstar.demo", "owner@northstar.demo"])
def test_a_cached_answer_is_not_served_without_access(world, login_as, email):
    asha, cedar = world["asha"], world["c"][CEDAR]
    ask(asha, cedar, DEADLINE_Q)
    assert cache(ask(asha, cedar, DEADLINE_Q).json()) == "HIT"
    r = ask(login_as(email), cedar, DEADLINE_Q)
    assert r.status_code == 403 and "cache" not in r.json()


def test_cached_answer_requires_a_session_and_an_authorized_document_filter(world, new_client):
    asha, c, ids = world["asha"], world["c"], world["ids"]
    ask(asha, c[CEDAR], DEADLINE_Q, document_id=ids["agreement"])
    assert ask(new_client(), c[CEDAR], DEADLINE_Q, document_id=ids["agreement"]).status_code == 401
    # the Cedar document id used as a filter under Juniper is refused before any cache lookup
    assert ask(asha, c[JUNIPER], DEADLINE_Q, document_id=ids["agreement"]).status_code == 403


def test_a_hit_for_one_user_is_served_to_another_authorized_user_of_the_client(world, login_as):
    """The cache is per client (not per user): the owner, who can see Cedar, gets Asha's entry,
    and its citation links are still authorized per request."""
    asha, cedar = world["asha"], world["c"][CEDAR]
    ask(asha, cedar, DEADLINE_Q)
    owner = login_as("owner@ledgerline.demo")
    hit = ask(owner, cedar, DEADLINE_Q).json()
    assert cache(hit) == "HIT"
    link = hit["citations"][0]["links"]["page_image"]
    assert owner.get(link).status_code == 200 and asha.get(link).status_code == 200
    for email in ["ravi@ledgerline.demo", "omar@northstar.demo"]:
        assert login_as(email).get(link).status_code == 403


def test_hit_citing_a_document_that_left_ready_is_recomputed(world):
    """No current route takes a document out of READY; if one ever does without bumping
    index_version, the cache still refuses to serve evidence from it."""
    from sqlalchemy import text

    from app.db import get_engine

    asha, juniper, harbour = world["asha"], world["c"][JUNIPER], world["ids"]["harbour"]
    q = "What GSTIN is listed for the supplier?"
    first = ask(asha, juniper, q).json()
    assert cache(first) == "MISS" and harbour in cited_docs(first)
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE documents SET status = 'PROCESSING' WHERE id = :d"), {"d": harbour})
    again = ask(asha, juniper, q).json()
    assert cache(again) == "MISS" and again["cache"]["reason"].startswith("a cited document is no longer READY")
    assert again["status"] == "not_found" and harbour not in cited_docs(again)
