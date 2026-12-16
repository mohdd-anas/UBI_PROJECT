"""Repeat-query reuse: the final grounded answer (status, answer, claims, citations, trace)
is stored per client and returned for an identical question asked again while nothing
relevant has changed. A hit skips retrieval, ranking and answer generation.

Identity (all hashed into cache_key, deterministic JSON):
    firm_id, client_id, client index_version, normalised question (+ follow-up text),
    document filter, retrieval_version, chunker version, embedding model,
    answer provider + model, answer_version
Lookup additionally checks firm_id, client_id and index_version as columns and that the
row has not expired. It runs only AFTER the route resolved the authorized ClientContext
(and the authorized document filter), so a cached answer is never served to someone who
could not ask the question.

Invalidation: publishing a READY document bumps clients.index_version in the same
transaction, so every older row stops matching immediately (no stale evidence); old rows
are deleted by cleanup. In addition, a hit is served only if every document it cites is
still READY in this client (anything that takes a document out of READY, such as a future
delete route, must also bump index_version; this check is the safety net). A result is only stored if index_version did not change while it
was computed, so an answer computed from a mixed index state is never cached.

Bounds: expires_at = now + QUERY_CACHE_TTL_SECONDS (default 24 h). On every write the
client's expired rows are deleted and only the QUERY_CACHE_MAX_PER_CLIENT (default 500)
most recently used rows are kept.

no_cache=true: computes fresh (status BYPASS) and REFRESHES the stored entry with the new
result, so a reviewer can force recomputation and the next normal ask is a HIT on it.
"""

import hashlib
import json
import re

from sqlalchemy import Connection, text

from app.config import get_settings
from app.indexing.chunks import CHUNKER_VERSION


def normalize(question: str) -> str:
    """Case, whitespace and trailing punctuation do not change the question."""
    q = " ".join(question.lower().split())
    return re.sub(r"[\s?.!]+$", "", q)


def versions(provider) -> dict:
    s = get_settings()
    return {"retrieval": s.retrieval_version, "chunker": CHUNKER_VERSION, "embedding": s.embed_model,
            "answer_provider": f"{provider.name}:{provider.model or '-'}", "answer": s.answer_version}


def cache_key(firm_id, client_id, index_version: int, question: str, document_id, vers: dict) -> str:
    identity = {"firm": str(firm_id), "client": str(client_id), "index_version": index_version,
                "question": question, "document": str(document_id) if document_id else None, "versions": vers}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def current_index_version(conn: Connection, ctx) -> int:
    return conn.execute(text("SELECT index_version FROM clients WHERE id = :c AND firm_id = :f"),
                        {"c": ctx.client_id, "f": ctx.firm_id}).scalar_one()


def lookup(conn: Connection, ctx, key: str, index_version: int):
    return conn.execute(
        text(
            "UPDATE query_cache SET hit_count = hit_count + 1, last_hit_at = now() "
            "WHERE firm_id = :f AND client_id = :c AND cache_key = :k AND index_version = :v AND expires_at > now() "
            "RETURNING result, created_at, expires_at"
        ),
        {"f": ctx.firm_id, "c": ctx.client_id, "k": key, "v": index_version},
    ).one_or_none()


def store(conn: Connection, ctx, key: str, index_version: int, question: str, document_id, vers: dict,
          result: dict):
    s = get_settings()
    row = conn.execute(
        text(
            "INSERT INTO query_cache (firm_id, client_id, cache_key, index_version, document_id, question_norm, "
            "versions, result, expires_at) VALUES (:f, :c, :k, :v, :d, :q, CAST(:vs AS JSONB), CAST(:r AS JSONB), "
            "now() + make_interval(secs => :ttl)) "
            "ON CONFLICT (firm_id, client_id, cache_key) DO UPDATE SET result = EXCLUDED.result, "
            "created_at = now(), expires_at = EXCLUDED.expires_at, last_hit_at = NULL, hit_count = 0 "
            "RETURNING created_at, expires_at"
        ),
        {"f": ctx.firm_id, "c": ctx.client_id, "k": key, "v": index_version, "d": document_id, "q": question,
         "vs": json.dumps(vers), "r": json.dumps(result, default=str), "ttl": s.query_cache_ttl_seconds},
    ).one()
    cleanup(conn, ctx.firm_id, ctx.client_id, s.query_cache_max_per_client)
    return row


def cleanup(conn: Connection, firm_id, client_id, keep: int) -> int:
    """Delete this client's expired rows and rows from older index versions, then all but
    the `keep` most recently used. Deterministic: ties broken by id."""
    n = conn.execute(
        text(
            "DELETE FROM query_cache q WHERE q.firm_id = :f AND q.client_id = :c AND (q.expires_at <= now() OR "
            "q.index_version <> (SELECT index_version FROM clients WHERE id = :c AND firm_id = :f))"
        ),
        {"f": firm_id, "c": client_id},
    ).rowcount
    n += conn.execute(
        text(
            "DELETE FROM query_cache WHERE id IN (SELECT id FROM query_cache WHERE firm_id = :f AND client_id = :c "
            "ORDER BY coalesce(last_hit_at, created_at) DESC, id DESC OFFSET :keep)"
        ),
        {"f": firm_id, "c": client_id, "keep": keep},
    ).rowcount
    return n


def cited_documents_still_ready(conn: Connection, ctx, result: dict) -> bool:
    """Second guard against stale evidence. Publishing a document always bumps index_version,
    but a document could also LEAVE the READY state (a future delete/reprocess must bump the
    version too). A hit whose citations point at a document that is no longer READY in this
    client is discarded and recomputed."""
    doc_ids = sorted({c["document_id"] for c in result.get("citations", [])})
    if not doc_ids:
        return True
    ready = conn.execute(
        text("SELECT count(*) FROM documents WHERE firm_id = :f AND client_id = :c AND status = 'READY' "
             "AND id = ANY(CAST(:ids AS uuid[]))"),
        {"f": ctx.firm_id, "c": ctx.client_id, "ids": doc_ids},
    ).scalar_one()
    return ready == len(doc_ids)


def answer_with_cache(conn: Connection, ctx, question: str, document_id=None, previous_question: str | None = None,
                      no_cache: bool = False) -> dict:
    """ctx and document_id must already be authorized by the caller (the route)."""
    import time

    from app.llm.answer import get_answer_provider
    from app.retrieval.service import ask

    t0 = time.perf_counter()
    provider = get_answer_provider()
    vers = versions(provider)
    norm = normalize(f"{previous_question} || {question}" if previous_question else question)
    version_before = current_index_version(conn, ctx)
    key = cache_key(ctx.firm_id, ctx.client_id, version_before, norm, document_id, vers)
    info = {"index_version": version_before, "key_prefix": key[:12], "ttl_seconds": get_settings().query_cache_ttl_seconds}

    if not get_settings().query_cache_enabled:
        no_cache, info["reason"] = True, "cache disabled by configuration"
    if not no_cache:
        hit = lookup(conn, ctx, key, version_before)
        conn.commit()
        if hit and not cited_documents_still_ready(conn, ctx, hit.result):
            hit, info["reason"] = None, "a cited document is no longer READY; recomputed"
        if hit:
            result = dict(hit.result)
            result["timings_ms"] = {"retrieval": 0.0, "answer": 0.0,
                                    "total": round((time.perf_counter() - t0) * 1000, 1),
                                    "original": result.get("timings_ms")}
            result["question"] = question
            return {**result, "cache": {**info, "status": "HIT", "cached_at": hit.created_at.isoformat(),
                                        "expires_at": hit.expires_at.isoformat()}}

    result = ask(conn, ctx, question, document_id, provider=provider, previous_question=previous_question)
    status = "BYPASS" if no_cache else "MISS"
    info = {**info, "status": status, "cached_at": None, "expires_at": None}
    if result["provider"].get("fallback_used"):
        info["stored"], info["reason"] = False, "answer provider fell back; not cached"
    elif current_index_version(conn, ctx) != version_before:
        info["stored"], info["reason"] = False, "index changed while answering; not cached"
    elif not get_settings().query_cache_enabled:
        info["stored"] = False
    else:
        row = store(conn, ctx, key, version_before, norm, document_id, vers, result)
        info.update(stored=True, cached_at=row.created_at.isoformat(), expires_at=row.expires_at.isoformat())
    conn.commit()
    return {**result, "cache": info}
