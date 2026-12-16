"""Search index (Phase 5): evidence chunks with full-text and vector columns, and the
per-user query history.

chunks
  firm_id + client_id + composite FK to documents (same tenant guarantee as pages);
  page_no references document_pages. tsv is a generated full-text column (english);
  embedding is vector(384) for the configured local model (BAAI/bge-small-en-v1.5).
  No ANN index: every search is restricted to one client's READY documents first and then
  ranked exactly. That is correct and fast at prototype scale (hundreds to a few thousand
  chunks per client); production at larger scale would add HNSW with filtered iterative
  scans or per-tenant partitions.

queries
  question + answer JSON per (firm, client, user). History is listed per client and user;
  earlier turns are never fed into a new answer.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE chunks (
            id              BIGSERIAL PRIMARY KEY,
            firm_id         UUID NOT NULL,
            client_id       UUID NOT NULL,
            document_id     UUID NOT NULL,
            chunk_no        INT NOT NULL,
            kind            TEXT NOT NULL CHECK (kind IN ('clause', 'text', 'table_row', 'fact_card')),
            page_no         INT NOT NULL,
            page_end        INT NOT NULL,
            section_path    TEXT[] NOT NULL DEFAULT '{}',
            section_text    TEXT NOT NULL DEFAULT '',   -- section_path joined with ' > ' (for full-text)
            text            TEXT NOT NULL,
            context         TEXT NOT NULL DEFAULT '',
            line_ids        TEXT[] NOT NULL DEFAULT '{}',
            bbox            REAL[],
            meta            JSONB NOT NULL DEFAULT '{}',
            tsv             TSVECTOR GENERATED ALWAYS AS (
                                setweight(to_tsvector('english', section_text), 'A')
                                || setweight(to_tsvector('english', text), 'B')
                                || setweight(to_tsvector('simple', text), 'C')) STORED,
            embedding       vector(384) NOT NULL,
            embed_model     TEXT NOT NULL,
            chunker_version TEXT NOT NULL,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (document_id, chunk_no),
            FOREIGN KEY (firm_id, client_id, document_id)
                REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE,
            FOREIGN KEY (document_id, page_no) REFERENCES document_pages(document_id, page_no) ON DELETE CASCADE
        );
        CREATE INDEX chunks_scope_idx ON chunks(firm_id, client_id, document_id);
        CREATE INDEX chunks_tsv_idx ON chunks USING GIN (tsv);

        CREATE TABLE queries (
            id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            firm_id      UUID NOT NULL,
            client_id    UUID NOT NULL,
            user_id      UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            document_id  UUID,
            question     TEXT NOT NULL,
            status       TEXT NOT NULL CHECK (status IN ('answered', 'not_found', 'conflict')),
            result       JSONB NOT NULL,
            index_version BIGINT NOT NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (firm_id, client_id) REFERENCES clients(firm_id, id) ON DELETE CASCADE,
            FOREIGN KEY (firm_id, client_id, document_id) REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE
        );
        CREATE INDEX queries_history_idx ON queries(client_id, user_id, created_at DESC);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE queries, chunks")
