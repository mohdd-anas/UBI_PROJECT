"""Query cache (Phase 6): reuse of the final grounded answer for a repeated question.

query_cache
  One row per (firm_id, client_id, cache_key). cache_key = SHA-256 over firm, client,
  client index_version, normalised question, document filter and the retrieval /
  chunker / embedding / answer versions. Lookups ALSO compare firm_id, client_id and
  index_version as columns, so a hash collision or a stale row can never cross a tenant
  or survive a newly published document. expires_at bounds lifetime; rows per client are
  capped on write. Old rows become unreachable immediately when index_version moves and
  are physically removed by the next cleanup.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-16
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE query_cache (
            id             BIGSERIAL PRIMARY KEY,
            firm_id        UUID NOT NULL,
            client_id      UUID NOT NULL,
            cache_key      CHAR(64) NOT NULL,
            index_version  INTEGER NOT NULL,
            document_id    UUID,
            question_norm  TEXT NOT NULL,
            versions       JSONB NOT NULL,
            result         JSONB NOT NULL,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at     TIMESTAMPTZ NOT NULL,
            last_hit_at    TIMESTAMPTZ,
            hit_count      INTEGER NOT NULL DEFAULT 0,
            UNIQUE (firm_id, client_id, cache_key),
            FOREIGN KEY (firm_id, client_id) REFERENCES clients(firm_id, id) ON DELETE CASCADE,
            FOREIGN KEY (firm_id, client_id, document_id) REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX query_cache_client_recency_idx ON query_cache (client_id, (coalesce(last_hit_at, created_at)))")
    op.execute("CREATE INDEX query_cache_expiry_idx ON query_cache (expires_at)")


def downgrade() -> None:
    op.execute("DROP TABLE query_cache")
