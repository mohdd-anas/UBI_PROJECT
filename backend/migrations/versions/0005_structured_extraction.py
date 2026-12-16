"""Structured extraction (Phase 4): document type, fields, parties, line items, warnings.

Every table carries firm_id + client_id with the composite FK to documents, like
document_pages, so structured data can never be attached across tenants. Money and
quantities are NUMERIC (exact decimal), never float. Missing values are NULL.

  document_structures   one row per document: type, counts, and the full JSON contract
  extracted_fields      one row per extracted scalar (invoice_number, seller.gstin, total, tax[0] ...)
  line_items            one row per line item, with raw cells and evidence
  extraction_warnings   reconciliation / review warnings (calculated, displayed, difference)

The structure stage replaces all four for its document (delete-then-insert), so reruns
never duplicate. Evidence page numbers reference document_pages.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TENANT = """
            firm_id      UUID NOT NULL,
            client_id    UUID NOT NULL,
            document_id  UUID NOT NULL,"""
TENANT_FK = """
            FOREIGN KEY (firm_id, client_id, document_id)
                REFERENCES documents(firm_id, client_id, id) ON DELETE CASCADE"""
PAGE_FK = """
            FOREIGN KEY (document_id, page_no) REFERENCES document_pages(document_id, page_no) ON DELETE CASCADE"""


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE document_structures ({TENANT}
            document_type      TEXT NOT NULL CHECK (document_type IN
                               ('invoice', 'credit_note', 'gst_registration', 'agreement', 'notice', 'register', 'other')),
            type_confidence    TEXT NOT NULL CHECK (type_confidence IN ('high', 'medium', 'low')),
            line_item_count    INT NOT NULL DEFAULT 0,
            warning_count      INT NOT NULL DEFAULT 0,
            needs_review       BOOLEAN NOT NULL DEFAULT false,
            result             JSONB NOT NULL,
            structurer_version TEXT NOT NULL,
            structure_ms       INT,
            structured_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (document_id),{TENANT_FK}
        );

        CREATE TABLE extracted_fields (
            id            BIGSERIAL PRIMARY KEY,{TENANT}
            name          TEXT NOT NULL,              -- e.g. invoice_number, seller.gstin, totals.tax
            ordinal       INT NOT NULL DEFAULT 0,      -- several taxes / charges
            value_text    TEXT,
            value_numeric NUMERIC(20, 4),
            value_date    DATE,
            raw           TEXT,
            status        TEXT NOT NULL CHECK (status IN ('clear', 'uncertain', 'needs_review')),
            method        TEXT NOT NULL,
            page_no       INT,
            line_ids      TEXT[] NOT NULL DEFAULT '{{}}',
            bbox          REAL[],
            source_text   TEXT,
            checks        JSONB,
            UNIQUE (document_id, name, ordinal),{TENANT_FK},{PAGE_FK}
        );

        CREATE TABLE line_items (
            id           BIGSERIAL PRIMARY KEY,{TENANT}
            item_no      INT NOT NULL CHECK (item_no >= 1),
            page_no      INT NOT NULL,
            description  TEXT,
            quantity     NUMERIC(20, 4),
            uom          TEXT,
            unit_price   NUMERIC(20, 4),
            amount       NUMERIC(20, 4),
            sku          TEXT,
            hsn          TEXT,
            tax_rate     NUMERIC(7, 3),
            status       TEXT NOT NULL CHECK (status IN ('clear', 'uncertain', 'needs_review')),
            raw_cells    JSONB NOT NULL,
            notes        JSONB NOT NULL DEFAULT '[]',
            source       TEXT NOT NULL,
            line_ids     TEXT[] NOT NULL DEFAULT '{{}}',
            bbox         REAL[],
            UNIQUE (document_id, item_no),{TENANT_FK},{PAGE_FK}
        );

        CREATE TABLE extraction_warnings (
            id          BIGSERIAL PRIMARY KEY,{TENANT}
            ordinal     INT NOT NULL,
            code        TEXT NOT NULL,
            severity    TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'review')),
            message     TEXT NOT NULL,
            check_type  TEXT,
            calculated  NUMERIC(20, 4),
            displayed   NUMERIC(20, 4),
            difference  NUMERIC(20, 4),
            page_no     INT,
            evidence    JSONB NOT NULL DEFAULT '[]',
            UNIQUE (document_id, ordinal),{TENANT_FK}
        );
        CREATE INDEX extraction_warnings_client_idx ON extraction_warnings(client_id, code);
        CREATE INDEX line_items_client_idx ON line_items(client_id, document_id);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE extraction_warnings, line_items, extracted_fields, document_structures")
