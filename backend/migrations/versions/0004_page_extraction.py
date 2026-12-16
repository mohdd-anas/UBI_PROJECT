"""Page-level extraction output (Phase 3).

document_pages gains the transcription and the layout/evidence JSON for each page.
Rows are still keyed by (document_id, page_no) and carry firm_id + client_id with the
composite FK from 0003, so evidence can never point across tenants.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE document_pages
            ADD COLUMN rotation_applied  SMALLINT NOT NULL DEFAULT 0 CHECK (rotation_applied IN (0, 90, 180, 270)),
            ADD COLUMN method            TEXT CHECK (method IN ('text_layer', 'ocr', 'mixed')),
            ADD COLUMN transcription     TEXT,
            ADD COLUMN layout            JSONB,
            ADD COLUMN ocr_confidence    REAL,
            ADD COLUMN flagged_regions   INT NOT NULL DEFAULT 0,
            ADD COLUMN warnings          JSONB NOT NULL DEFAULT '[]',
            ADD COLUMN extractor_version TEXT,
            ADD COLUMN extract_ms        INT,
            ADD COLUMN extracted_at      TIMESTAMPTZ;

        ALTER TABLE documents ADD COLUMN extraction_summary JSONB;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE documents DROP COLUMN extraction_summary;
        ALTER TABLE document_pages
            DROP COLUMN rotation_applied, DROP COLUMN method, DROP COLUMN transcription, DROP COLUMN layout,
            DROP COLUMN ocr_confidence, DROP COLUMN flagged_regions, DROP COLUMN warnings,
            DROP COLUMN extractor_version, DROP COLUMN extract_ms, DROP COLUMN extracted_at;
        """
    )
