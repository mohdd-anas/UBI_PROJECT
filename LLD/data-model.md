# Data model

PostgreSQL 16 with the `vector` extension. Migrations: `backend/migrations/versions/0001…0007`.
All ids are UUIDs except append-only tables (bigint identity).

## Entity overview

```mermaid
erDiagram
  firms ||--o{ firm_memberships : has
  users ||--o{ firm_memberships : "member of"
  firms ||--o{ clients : owns
  clients ||--o{ client_assignments : "assigned to"
  users ||--o{ client_assignments : ""
  users ||--o{ sessions : ""
  firms ||--o{ invites : ""
  clients ||--o{ documents : contains
  documents ||--|| document_blobs : bytes
  documents ||--|| jobs : "one job"
  documents ||--o{ document_events : audit
  documents ||--o{ document_pages : "1-based pages"
  documents ||--o| document_structures : "structured result"
  documents ||--o{ extracted_fields : ""
  documents ||--o{ line_items : ""
  documents ||--o{ extraction_warnings : ""
  documents ||--o{ chunks : "search index"
  clients ||--o{ queries : "per-user history"
  clients ||--o{ query_cache : "per-client reuse"
```

## Tables

| Table | Key columns | Notes |
|---|---|---|
| `firms` | `id`, `name` | a tenant |
| `users` | `id`, `email` UNIQUE, `password_hash` (argon2), `display_name` | |
| `firm_memberships` | (`firm_id`, `user_id`) PK, `role` enum `owner, admin, accountant, client_user` | |
| `clients` | `id`, `firm_id`, `name`, **`index_version`** | UNIQUE (`firm_id`, `id`); UNIQUE (`firm_id`, lower(`name`)) |
| `client_assignments` | `firm_id`, `client_id`, `user_id` | FK (`firm_id`, `client_id`) → `clients (firm_id, id)` |
| `sessions` | `token_hash` (SHA-256 of the cookie), `user_id`, `expires_at` | raw token never stored |
| `invites` | `firm_id`, `email`, `role` (not owner), `client_id` (required for client_user), `token_hash`, `expires_at`, `accepted_at` | 7-day expiry |
| `documents` | `id`, `firm_id`, `client_id`, `filename`, `content_type`, `size_bytes`, **`sha256`**, `page_count`, `status` enum, `current_stage`, `completed_stages[]`, `failed_stage` enum, `error_code`, `error_message`, `ready_at`, `extraction_summary` | **UNIQUE (`client_id`, `sha256`)**; UNIQUE (`firm_id`, `client_id`, `id`) |
| `document_blobs` | `document_id`, `data` bytea | original bytes |
| `jobs` | `id`, `firm_id`, `client_id`, `document_id` UNIQUE, `status` (`queued, running, succeeded, failed`), `attempts`, `max_attempts`, `run_after`, `locked_by`, `lease_until`, `last_error`, `fault_injection` | partial indexes on queued `run_after` and running (`firm_id`, `lease_until`) |
| `document_events` | `document_id`, `event`, `attempt`, `stage`, `detail`, `created_at` | QUEUED, PROCESSING, STAGE_COMPLETED, RETRY_SCHEDULED, LEASE_EXPIRED_RECLAIMED, FAILED, READY, RETRY_REQUESTED |
| `upload_events` | `filename`, `sha256`, `outcome` (created / duplicate / rejected), `reason` | every upload attempt, including rejections |
| `worker_heartbeats` | `worker_id`, `last_seen_at` | |
| `document_pages` | (`document_id`, `page_no`) — **1-based**; `width`, `height`, `rotation_applied`, `method` (text_layer / ocr / mixed), `transcription`, `layout` JSONB, `ocr_confidence`, `flagged_regions`, `warnings` JSONB, `extract_ms` | layout = lines, words, boxes, confidence, status, tables |
| `document_structures` | `document_id`, `document_type`, `type_confidence`, `line_item_count`, `warning_count`, `needs_review`, `result` JSONB (`practicedesk.structured/1`) | |
| `extracted_fields` | `name`, `ordinal`, `value_text`, `value_numeric` NUMERIC, `value_date`, `raw`, `status` (clear / uncertain / needs_review), `page_no`, `line_ids[]`, `bbox[]`, `source_text` | NULL = missing; never 0 |
| `line_items` | `item_no`, `page_no`, `description`, `quantity`, `uom`, `unit_price`, `amount`, `sku`, `hsn`, `tax_rate` (all NUMERIC, nullable), `status`, `raw_cells` JSONB, `line_ids[]`, `bbox[]` | |
| `extraction_warnings` | `code`, `severity`, `message`, `check_type`, `calculated`, `displayed`, `difference`, `page_no`, `evidence` | reconciliation mismatches are warnings, values are never changed |
| `chunks` | `document_id`, `chunk_no`, `kind` (clause / text / table_row / fact_card), `page_no`, `page_end`, `section_path[]`, `section_text`, `text`, `context`, `line_ids[]`, `bbox[]`, `meta` JSONB, **`tsv` tsvector**, **`embedding vector(384)`**, `embed_model`, `chunker_version` | GIN on `tsv`; btree (`firm_id`, `client_id`, `document_id`) |
| `queries` | `user_id`, `document_id`, `question`, `status` (answered / not_found / conflict), `result` JSONB, `index_version` | per-user history |
| `query_cache` | `cache_key` (SHA-256), `index_version`, `document_id`, `question_norm`, `versions` JSONB, `result` JSONB, `expires_at`, `last_hit_at`, `hit_count` | UNIQUE (`firm_id`, `client_id`, `cache_key`) |

## Tenant constraints (defence in depth)

1. Every tenant-owned table has both `firm_id` and `client_id` columns.
2. `clients` has UNIQUE (`firm_id`, `id`); `documents` has UNIQUE (`firm_id`, `client_id`, `id`).
3. Child tables use **composite foreign keys**:
   `(firm_id, client_id) → clients (firm_id, id)` and
   `(firm_id, client_id, document_id) → documents (firm_id, client_id, id)`, all `ON DELETE CASCADE`.
   A chunk, page, job or cache row therefore cannot reference a document of a different client
   or firm, even through a bug (test: `test_database_rejects_cross_firm_assignment_even_without_the_api`,
   `test_structured_rows_carry_the_documents_tenant`).
4. Deduplication identity is (`client_id`, `sha256`): the same bytes in two clients are two
   documents and never share rows.

## Money and missing values

Money and quantities are `NUMERIC` in the database and `Decimal` in Python; in JSON they are
strings (`"1240.00"`) so no float rounding occurs. A value that is not printed or not readable
is `NULL`/`null`; a printed `0.00` stays `0`
(`test_missing_is_null_and_zero_is_zero_in_the_database`). Signs and parentheses on credit
notes are preserved.
