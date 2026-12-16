"""Documents, blobs, pages, durable job queue, history events.

Boundaries: every row carries firm_id + client_id with composite foreign keys back
to clients(firm_id, id) / documents(firm_id, client_id, id), so a document, page
or job can never be attached to another tenant's client.

Deduplication: UNIQUE(client_id, sha256) -- identity is the bytes within one client
workspace, never the filename.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TYPE document_status AS ENUM ('QUEUED', 'PROCESSING', 'READY', 'FAILED');
        CREATE TYPE failure_kind AS ENUM ('EXTRACTION', 'INDEXING');

        CREATE TABLE documents (
            id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            firm_id           UUID NOT NULL,
            client_id         UUID NOT NULL,
            filename          TEXT NOT NULL,
            content_type      TEXT NOT NULL CHECK (content_type IN ('application/pdf', 'image/png', 'image/jpeg')),
            size_bytes        BIGINT NOT NULL CHECK (size_bytes > 0),
            sha256            CHAR(64) NOT NULL,
            page_count        INT,
            status            document_status NOT NULL DEFAULT 'QUEUED',
            current_stage     TEXT,
            completed_stages  TEXT[] NOT NULL DEFAULT '{}',
            failed_stage      failure_kind,
            error_code        TEXT,
            error_message     TEXT,
            uploaded_by       UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
            ready_at          TIMESTAMPTZ,
            FOREIGN KEY (firm_id, client_id) REFERENCES clients(firm_id, id) ON DELETE CASCADE,
            UNIQUE (client_id, sha256),
            UNIQUE (firm_id, client_id, id)
        );
        CREATE INDEX documents_client_idx ON documents(client_id, created_at DESC);

        CREATE TABLE document_blobs (
            document_id  UUID PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            data         BYTEA NOT NULL
        );

        CREATE TABLE document_pages (
            firm_id         UUID NOT NULL,
            client_id       UUID NOT NULL,
            document_id     UUID NOT NULL,
            page_no         INT NOT NULL CHECK (page_no >= 1),
            width           REAL NOT NULL,
            height          REAL NOT NULL,
            text_layer_chars INT NOT NULL DEFAULT 0,
            PRIMARY KEY (document_id, page_no),
            FOREIGN KEY (firm_id, client_id, document_id)
                REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE
        );

        CREATE TABLE jobs (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            firm_id         UUID NOT NULL,
            client_id       UUID NOT NULL,
            document_id     UUID NOT NULL UNIQUE,      -- one job per document; a retry re-queues it
            status          TEXT NOT NULL DEFAULT 'queued'
                            CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            attempts        INT NOT NULL DEFAULT 0,
            max_attempts    INT NOT NULL CHECK (max_attempts >= 1),
            run_after       TIMESTAMPTZ NOT NULL DEFAULT now(),
            locked_by       TEXT,
            lease_until     TIMESTAMPTZ,
            last_error      TEXT,
            fault_injection TEXT,                      -- demo/test only; see app.jobs.faults
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at     TIMESTAMPTZ,
            FOREIGN KEY (firm_id, client_id, document_id)
                REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE
        );
        CREATE INDEX jobs_queued_idx ON jobs(run_after) WHERE status = 'queued';
        CREATE INDEX jobs_running_idx ON jobs(firm_id, lease_until) WHERE status = 'running';

        CREATE TABLE document_events (
            id           BIGSERIAL PRIMARY KEY,
            firm_id      UUID NOT NULL,
            client_id    UUID NOT NULL,
            document_id  UUID NOT NULL,
            event        TEXT NOT NULL,
            attempt      INT,
            stage        TEXT,
            detail       TEXT,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (firm_id, client_id, document_id)
                REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE
        );
        CREATE INDEX document_events_doc_idx ON document_events(document_id, id);

        CREATE TABLE upload_events (
            id           BIGSERIAL PRIMARY KEY,
            firm_id      UUID NOT NULL,
            client_id    UUID NOT NULL,
            user_id      UUID REFERENCES users(id) ON DELETE SET NULL,
            filename     TEXT NOT NULL,
            size_bytes   BIGINT,
            sha256       CHAR(64),
            outcome      TEXT NOT NULL CHECK (outcome IN ('created', 'duplicate', 'rejected')),
            document_id  UUID,                         -- created/duplicate: the document returned
            reason       TEXT,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (firm_id, client_id) REFERENCES clients(firm_id, id) ON DELETE CASCADE
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE upload_events, document_events, jobs, document_pages, document_blobs, documents;
        DROP TYPE failure_kind;
        DROP TYPE document_status;
        """
    )
