"""Ask a question in one authorized client workspace (optionally one authorized document).

    scope (firm, client, [document]) -> hybrid search (READY only) [+ party fact cards]
        -> evidence E1..En -> answer provider -> server-side validation -> citations
        -> stored in the user's query history for this client

Previous questions are never added to a new prompt, so switching clients cannot carry
evidence across workspaces. index_version (bumped when a document becomes READY) is
recorded with every answer and is part of the query-cache key (retrieval/cache.py).
"""

import time

from sqlalchemy import Connection, text

from app.llm.answer import NOT_FOUND, get_answer_provider, provider_status
from app.retrieval.extractive import plan
from app.retrieval.grounding import validate
from app.retrieval.search import Hit, Scope, fact_cards, search

EVIDENCE_LIMIT = 8
CARD_LIMIT = 40
QUOTE_CHARS = 600


def _evidence(hits: list[Hit]) -> list[dict]:
    return [{"id": f"E{i}", "chunk_id": h.chunk_id, "document_id": h.document_id, "document": h.filename,
             "page": h.page_no, "page_end": h.page_end, "section": " > ".join(h.section_path) or None,
             "kind": h.kind, "text": h.text, "context": h.context, "line_ids": h.line_ids, "bbox": h.bbox,
             "meta": h.meta}
            for i, h in enumerate(hits, start=1)]


def _citation(n: int, e: dict, client_id, quote: str | None) -> dict:
    base = f"/api/clients/{client_id}/documents/{e['document_id']}"
    return {
        "n": n, "evidence_id": e["id"], "chunk_id": e["chunk_id"], "document_id": e["document_id"],
        "filename": e["document"], "page_no": e["page"], "page_end": e["page_end"], "section": e["section"],
        "context": e["context"], "kind": e["kind"], "quote": (quote or e["text"])[:QUOTE_CHARS],
        "line_ids": e["line_ids"], "bbox": e["bbox"],
        "links": {"page": f"{base}/pages/{e['page']}", "page_image": f"{base}/pages/{e['page']}/image",
                  "file": f"{base}/file"},
    }


def ask(conn: Connection, ctx, question: str, document_id=None, provider=None, previous_question: str | None = None) -> dict:
    """previous_question: the text of an earlier question by the same user in the same client
    (already ownership-checked by the route). Only its TEXT joins the retrieval query."""
    t0 = time.perf_counter()
    retrieval_question = f"{previous_question} {question}" if previous_question else question
    index_version = conn.execute(
        text("SELECT index_version FROM clients WHERE id = :c AND firm_id = :f"),
        {"c": ctx.client_id, "f": ctx.firm_id},
    ).scalar_one()
    scope = Scope(ctx.firm_id, ctx.client_id, document_id)
    hits, trace = search(conn, scope, retrieval_question, limit=EVIDENCE_LIMIT)
    trace["follow_up_of_question"] = previous_question
    roles = sorted({r for step in plan(retrieval_question) for r in step["roles"]})
    if roles:
        seen = {h.chunk_id for h in hits}
        extra = [c for c in fact_cards(conn, scope, roles + ["gst_registrant"], CARD_LIMIT) if c.chunk_id not in seen]
        hits = hits + extra
        trace["party_fact_cards"] = {"roles": roles, "added": len(extra)}
    evidence = _evidence(hits)
    t_retrieval = time.perf_counter()

    provider = provider or get_answer_provider()
    raw = provider.answer(retrieval_question, evidence) if evidence else None
    t_answer = time.perf_counter()
    by_id = {e["id"]: e for e in evidence}
    from app.llm.answer import ProviderAnswer

    result, rejected = validate(raw or ProviderAnswer("not_found"), by_id)

    citations: list[dict] = []
    number_of: dict[str, int] = {}
    parts = []
    for c in result.claims:
        nums = []
        for eid in c.evidence_ids:
            if eid not in number_of:
                number_of[eid] = len(citations) + 1
                quote = c.text.split("“", 1)[1].split("”", 1)[0] if "“" in c.text else None
                citations.append(_citation(number_of[eid], by_id[eid], ctx.client_id, quote))
            nums.append(number_of[eid])
        if c.role != "gap" or result.status == "not_found":
            parts.append({"text": c.text, "role": c.role, "citations": nums})
    lines = [f"{p['text']} " + "".join(f"[{n}]" for n in p["citations"]) for p in parts if p["role"] != "gap"]
    if result.status != "not_found" and result.explanation and any(c.role == "gap" for c in result.claims):
        lines.append(f"{NOT_FOUND[:-1]} for part of the question: {result.explanation}")
    answer_text = NOT_FOUND if result.status == "not_found" else "\n".join(lines)
    if result.status == "not_found" and result.explanation:
        explanation = result.explanation
    else:
        explanation = result.explanation or None
    trace["selected_evidence"] = [{"evidence_id": e["id"], "chunk_id": e["chunk_id"], "filename": e["document"],
                                   "page_no": e["page"], "section": e["section"], "kind": e["kind"]}
                                  for e in evidence]
    trace["rejected_claims"] = rejected
    status_info = provider_status()
    if getattr(provider, "last_error", None):
        status_info["fallback_used"] = provider.last_error
    return {
        "status": result.status,
        "answer": answer_text,
        "explanation": explanation,
        "claims": parts,
        "citations": citations,
        "question": question,
        "document_id": str(document_id) if document_id else None,
        "index_version": index_version,
        "provider": status_info,
        "timings_ms": {"retrieval": round((t_retrieval - t0) * 1000, 1),
                       "answer": round((t_answer - t_retrieval) * 1000, 1),
                       "total": round((time.perf_counter() - t0) * 1000, 1)},
        "retrieval": trace,
    }
