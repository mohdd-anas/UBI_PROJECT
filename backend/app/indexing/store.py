"""Writing a document's chunks. Idempotent: the document's chunks are deleted and
re-inserted in the runner's transaction, so a re-index or a retry after a crash leaves
exactly one current chunk set (never duplicates, never stale chunks)."""

import json

from sqlalchemy import Connection, text

from app.indexing.chunks import CHUNKER_VERSION, Chunk
from app.indexing.embed import vector_literal


def replace_chunks(conn: Connection, doc, chunks: list[Chunk], vectors: list[list[float]], model: str) -> int:
    key = {"d": doc.id, "f": doc.firm_id, "c": doc.client_id}
    conn.execute(text("DELETE FROM chunks WHERE document_id = :d AND firm_id = :f AND client_id = :c"), key)
    rows = [
        {**key, "n": i, "k": c.kind, "p": c.page_no, "pe": c.page_end, "sp": c.section_path,
         "st": " > ".join(c.section_path), "t": c.text, "ctx": c.context, "ids": c.line_ids,
         "bbox": list(c.bbox) if c.bbox else None, "meta": json.dumps(c.meta, default=str),
         "emb": vector_literal(v), "model": model, "ver": CHUNKER_VERSION}
        for i, (c, v) in enumerate(zip(chunks, vectors, strict=True), start=1)
    ]
    if rows:
        conn.execute(
            text(
                "INSERT INTO chunks (firm_id, client_id, document_id, chunk_no, kind, page_no, page_end, section_path, "
                "section_text, text, context, line_ids, bbox, meta, embedding, embed_model, chunker_version) "
                "VALUES (:f, :c, :d, :n, :k, :p, :pe, :sp, :st, :t, :ctx, :ids, :bbox, CAST(:meta AS JSONB), "
                "CAST(:emb AS vector), :model, :ver)"
            ),
            rows,
        )
    return len(rows)
