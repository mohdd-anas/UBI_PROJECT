"""Question answering in one client workspace. Every route depends on get_client_context, so
the firm and client come from the server-side authorization, never from the request body.

POST /api/clients/{client_id}/query     {question, document_id?, follow_up_to?, no_cache?}
     response.cache = {status: HIT|MISS|BYPASS, index_version, cached_at, expires_at, key_prefix}
     The cache is consulted only after the client context and document filter are authorized.
GET  /api/clients/{client_id}/queries   the caller's own history in this client
GET  /api/clients/{client_id}/answer-provider   which answer provider is active
"""

import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app.authz import ClientContext, forbidden, get_client_context
from app.db import get_db
from app.llm.answer import provider_status
from app.routes.documents import load_document

router = APIRouter(prefix="/api/clients/{client_id}", tags=["query"])


class QueryIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    document_id: UUID | None = None
    follow_up_to: UUID | None = None
    no_cache: bool = False  # recompute (BYPASS) and refresh the cached entry


@router.post("/query")
def query(body: QueryIn, ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)) -> dict:
    from app.retrieval.cache import answer_with_cache

    question = " ".join(body.question.split())
    document_id = None
    if body.document_id:
        doc = load_document(db, ctx, body.document_id)  # 403 unless it belongs to THIS authorized client
        if doc.status != "READY":
            raise HTTPException(status_code=409, detail={"code": "DOCUMENT_NOT_READY", "status": doc.status})
        document_id = doc.id
    previous = None
    if body.follow_up_to:
        previous = db.execute(
            text("SELECT question FROM queries WHERE id = :q AND firm_id = :f AND client_id = :c AND user_id = :u"),
            {"q": body.follow_up_to, "f": ctx.firm_id, "c": ctx.client_id, "u": ctx.user_id},
        ).scalar_one_or_none()
        if previous is None:
            raise forbidden()  # another client's / user's query id looks exactly like a missing one
    db.rollback()

    result = answer_with_cache(db, ctx, question, document_id, previous_question=previous, no_cache=body.no_cache)
    stored = db.execute(
        text(
            "INSERT INTO queries (firm_id, client_id, user_id, document_id, question, status, result, index_version) "
            "VALUES (:f, :c, :u, :d, :q, :s, CAST(:r AS JSONB), :v) RETURNING id, created_at"
        ),
        {"f": ctx.firm_id, "c": ctx.client_id, "u": ctx.user_id, "d": document_id, "q": question,
         "s": result["status"], "r": json.dumps(result, default=str), "v": result["index_version"]},
    ).one()
    db.commit()
    return {"query_id": str(stored.id), "created_at": stored.created_at.isoformat(), **result}


@router.get("/queries")
def history(ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)) -> dict:
    rows = db.execute(
        text(
            "SELECT id, question, status, document_id, result->>'answer' AS answer, created_at FROM queries "
            "WHERE firm_id = :f AND client_id = :c AND user_id = :u ORDER BY created_at DESC LIMIT 50"
        ),
        {"f": ctx.firm_id, "c": ctx.client_id, "u": ctx.user_id},
    ).all()
    return {"client_id": str(ctx.client_id), "queries": [
        {"query_id": str(r.id), "question": r.question, "status": r.status, "answer": r.answer,
         "document_id": str(r.document_id) if r.document_id else None, "created_at": r.created_at.isoformat()}
        for r in rows]}


@router.get("/answer-provider")
def answer_provider(ctx: ClientContext = Depends(get_client_context)) -> dict:
    return provider_status()
