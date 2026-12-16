"""Hybrid retrieval over one client's READY documents.

    question -> keyword candidates (PostgreSQL full-text, OR of the question's terms)
             -> vector candidates  (pgvector cosine distance to the query embedding)
             -> exact identifier matches (GSTINs, document numbers: substring match)
             -> Reciprocal Rank Fusion: score = sum over lists of 1 / (60 + rank)

TENANT AND READY SCOPING happen inside every SQL statement:
    chunks.firm_id = :firm AND chunks.client_id = :client
    AND documents.status = 'READY'  (joined on the same firm/client/id)
    [AND chunks.document_id = :document]   (only an already-authorized document id)
There is no unscoped search path: Scope can only be built from an authorized ClientContext.
"""

import re
import time
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import Connection, text

from app.indexing.embed import get_embedder, vector_literal

RRF_K = 60
CANDIDATES = 40
PER_DOCUMENT = 3  # first pass of the final selection takes at most this many chunks per document
EXACT_BOOST = 1.0 / RRF_K  # an exact identifier hit counts like an extra first-place list

STOPWORDS = set("""a an the of for to in on at by with from and or is are was were be been what which who whom whose
when where why how does do did our your their its it this that these those there any some me my we us you
please tell give list show find state states listed stated say says about between than then""".split())
ID_TOKEN = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{4,}\b", re.I)


@dataclass(frozen=True)
class Scope:
    firm_id: UUID
    client_id: UUID
    document_id: UUID | None = None  # must already be authorized for this client


@dataclass
class Hit:
    chunk_id: int
    document_id: str
    filename: str
    kind: str
    page_no: int
    page_end: int
    section_path: list[str]
    text: str
    context: str
    line_ids: list[str]
    bbox: list[float] | None
    meta: dict
    score: float = 0.0
    ranks: dict = field(default_factory=dict)  # list name -> (rank, raw score)

    def trace(self) -> dict:
        return {"chunk_id": self.chunk_id, "document_id": self.document_id, "filename": self.filename,
                "kind": self.kind, "page_no": self.page_no, "section": " > ".join(self.section_path) or None,
                "score": round(self.score, 5),
                "ranks": {k: {"rank": r, "score": round(s, 4)} for k, (r, s) in self.ranks.items()},
                "preview": self.text[:160]}


def terms(question: str) -> list[str]:
    words = re.findall(r"[A-Za-z0-9]+", question.lower())
    return list(dict.fromkeys(w for w in words if w not in STOPWORDS and len(w) > 1))


def identifiers(question: str) -> list[str]:
    return list(dict.fromkeys(m.group(0) for m in ID_TOKEN.finditer(question)))


SCOPE_SQL = """
    FROM chunks c
    JOIN documents d ON d.id = c.document_id AND d.firm_id = c.firm_id AND d.client_id = c.client_id
    {extra_from}
    WHERE c.firm_id = :firm AND c.client_id = :client AND d.status = 'READY'
      AND (CAST(:doc AS uuid) IS NULL OR c.document_id = CAST(:doc AS uuid))
"""
COLUMNS = ("c.id, c.document_id, d.filename, c.kind, c.page_no, c.page_end, c.section_path, c.text, c.context, "
           "c.line_ids, c.bbox, c.meta")


def _hit(r) -> Hit:
    return Hit(r.id, str(r.document_id), r.filename, r.kind, r.page_no, r.page_end, list(r.section_path), r.text,
               r.context, list(r.line_ids), list(r.bbox) if r.bbox else None, r.meta)


def search(conn: Connection, scope: Scope, question: str, *, limit: int = 8) -> tuple[list[Hit], dict]:
    t0 = time.perf_counter()
    params = {"firm": scope.firm_id, "client": scope.client_id, "doc": scope.document_id, "n": CANDIDATES}
    hits: dict[int, Hit] = {}

    def add(rows, name, score_attr):
        for rank, r in enumerate(rows, start=1):
            h = hits.setdefault(r.id, _hit(r))
            h.ranks[name] = (rank, float(getattr(r, score_attr)))
            h.score += 1.0 / (RRF_K + rank)

    # 1. keyword
    qterms = terms(question)
    kw_rows = []
    if qterms:
        kw_rows = conn.execute(
            text(f"SELECT {COLUMNS}, ts_rank(c.tsv, q.q) AS s "
                 + SCOPE_SQL.format(extra_from="CROSS JOIN (SELECT to_tsquery('english', :q) AS q) q")
                 + " AND c.tsv @@ q.q ORDER BY s DESC, c.id LIMIT :n"),
            {**params, "q": " | ".join(qterms)},
        ).all()
    add(kw_rows, "keyword", "s")
    t_kw = time.perf_counter()

    # 2. vector
    qvec = get_embedder().query(question)
    t_emb = time.perf_counter()
    vec_rows = conn.execute(
        text(f"SELECT {COLUMNS}, 1 - (c.embedding <=> CAST(:v AS vector)) AS s {SCOPE_SQL.format(extra_from='')} "
             "ORDER BY c.embedding <=> CAST(:v AS vector), c.id LIMIT :n"),
        {**params, "v": vector_literal(qvec)},
    ).all()
    add(vec_rows, "vector", "s")
    t_vec = time.perf_counter()

    # 3. exact identifiers
    ids = identifiers(question)
    for tok in ids:
        rows = conn.execute(
            text(f"SELECT {COLUMNS}, 1.0 AS s {SCOPE_SQL.format(extra_from='')} AND c.text ILIKE :pat ORDER BY c.id LIMIT :n"),
            {**params, "pat": f"%{tok}%"},
        ).all()
        for r in rows:
            h = hits.setdefault(r.id, _hit(r))
            if "exact" not in h.ranks:
                h.ranks["exact"] = (1, 1.0)
                h.score += EXACT_BOOST

    ranked = diversify(sorted(hits.values(), key=lambda h: (-h.score, h.chunk_id)), limit)
    t_end = time.perf_counter()
    trace = {
        "method": "hybrid: postgres full-text + pgvector cosine (+ exact identifier match), reciprocal rank fusion k=60",
        "scope": {"client_id": str(scope.client_id), "document_id": str(scope.document_id) if scope.document_id else None,
                  "documents": "READY only"},
        "query_terms": qterms, "identifiers": ids,
        "candidates": {"keyword": len(kw_rows), "vector": len(vec_rows), "fused": len(hits)},
        "timings_ms": {"keyword": round((t_kw - t0) * 1000, 1), "embed_query": round((t_emb - t_kw) * 1000, 1),
                       "vector": round((t_vec - t_emb) * 1000, 1), "total": round((t_end - t0) * 1000, 1)},
        "selection": f"top {limit}, at most {PER_DOCUMENT} per document first, then by score",
        "ranked": [h.trace() for h in ranked[: max(limit, 12)]],
    }
    return ranked[:limit], trace


def diversify(ranked: list[Hit], limit: int) -> list[Hit]:
    """Keep the fused order, but let no single document fill the evidence window: take at
    most PER_DOCUMENT chunks per document first, then fill with the rest in score order."""
    first, rest, per_doc = [], [], {}
    for h in ranked:
        n = per_doc.get(h.document_id, 0)
        (first if n < PER_DOCUMENT and len(first) < limit else rest).append(h)
        per_doc[h.document_id] = n + 1
    return first + rest


def fact_cards(conn: Connection, scope: Scope, roles: list[str], limit: int = 200) -> list[Hit]:
    """Structured fact cards for the given party roles, same tenant + READY scope as search."""
    rows = conn.execute(
        text(f"SELECT {COLUMNS} {SCOPE_SQL.format(extra_from='')} AND c.kind = 'fact_card' "
             "AND c.meta->>'role' = ANY(:roles) ORDER BY d.created_at, c.chunk_no LIMIT :lim"),
        {"firm": scope.firm_id, "client": scope.client_id, "doc": scope.document_id, "roles": roles, "lim": limit},
    ).all()
    return [_hit(r) for r in rows]
