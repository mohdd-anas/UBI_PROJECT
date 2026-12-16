"""Phase 0 baseline: pgvector extension and worker heartbeats.

Revision ID: 0001
Revises:
Create Date: 2026-12-16
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        """
        CREATE TABLE worker_heartbeats (
            worker_id    TEXT PRIMARY KEY,
            started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE worker_heartbeats")
