# Upload, background processing, extraction and structuring

## 1. Upload validation (`backend/app/documents/ingest.py`, `routes/documents.py`)

Order of checks for `POST /api/clients/{client_id}/documents`:

1. **Authorization first** (`get_client_context`) — the body is not read for an unauthorized caller.
2. Declared `Content-Length` above `20 files × 20 MB` → 413; non-multipart → 415.
3. At most `MAX_FILES_PER_UPLOAD` = 20 files per request.
4. Per file (each file is independent and commits its own transaction):
   - read at most `MAX_UPLOAD_BYTES + 1` (20 MB + 1) → `FILE_TOO_LARGE` (413) / `EMPTY_FILE` (422)
   - type from **magic bytes**, never the extension: `%PDF-` (first 1 KB), PNG signature,
     JPEG `FF D8 FF` → otherwise `UNSUPPORTED_TYPE` (415)
   - filename is cleaned (path components and control characters removed, ≤ 200 chars);
     it is metadata only and never used as a path
   - SHA-256 of the bytes → deduplication (below)
   - workspace limits: 50 PDFs and 200 documents per client (FAILED documents do not count)
     → `PDF_LIMIT_REACHED` / `DOCUMENT_LIMIT_REACHED` (409)
   - one transaction: `documents` (QUEUED) + `document_blobs` + `jobs` (queued) +
     `document_events` + `upload_events` → per-file `202`
5. Response: 202 if any file was created, 200 if only duplicates, with per-file results. No
   extraction or indexing has happened yet.

Limits that are checked later by the worker (the file is stored, then fails permanently with a
clear code): more than `MAX_PDF_PAGES` = 100 pages (`TOO_MANY_PAGES`), image above 40 MP
(`IMAGE_TOO_LARGE`), encrypted PDF (`ENCRYPTED_PDF`), unreadable/corrupt file
(`UNREADABLE_FILE`), no pages (`EMPTY_DOCUMENT`). All limits are configuration
(`backend/app/config.py`, overridable by environment variables).

## 2. SHA-256 deduplication rules

Identity = (`client_id`, `sha256(bytes)`), enforced by `UNIQUE (client_id, sha256)`.

| Case | Result |
|---|---|
| same bytes, same client (any filename) | existing `document_id` returned, `duplicate: true`, `duplicate_of_filename`; **no new document, job or chunks** (no duplicate search hit) |
| same filename, different bytes, same client | a **new** document |
| same bytes, different client (same or other firm) | a **separate** document — tenants never share rows |

Every attempt is recorded in `upload_events` (`created` / `duplicate` / `rejected` + reason).
Tests: `tests/test_documents_upload.py` (`test_same_bytes_same_client_returns_existing_document_and_no_new_job`,
`test_different_filename_identical_bytes_is_a_duplicate`, `test_same_filename_different_bytes_is_a_new_document`,
`test_same_bytes_in_a_different_client_is_a_separate_document`, `test_duplicate_inside_one_batch`).

## 3. Blob abstraction

Original bytes are in `document_blobs (document_id, data bytea)`, written in the same
transaction as the document row, read by the worker in a short read transaction and by
`GET …/file` and `GET …/pages/{n}/image` after authorization. Nothing is written to the
container filesystem, which is why the container can be replaced at any time. In production
the table would hold only a storage key (the SHA-256) and the bytes would live in object
storage (see `HLD/production-scale.md`).

## 4. Job queue (`backend/app/jobs/queue.py`)

One `jobs` row per document (`UNIQUE (document_id)`). States: `queued → running →
succeeded | failed`; a manual retry moves `failed → queued`.

**Claim** (one SQL statement, `CLAIM_SQL`):

```sql
WITH running AS (SELECT firm_id, count(*) n FROM jobs
                 WHERE status='running' AND lease_until > now() GROUP BY firm_id),
candidate AS (
  SELECT j.id FROM jobs j LEFT JOIN running r ON r.firm_id = j.firm_id
  WHERE ((j.status='queued' AND j.run_after <= now())            -- due
      OR (j.status='running' AND j.lease_until <= now()))         -- abandoned by a dead worker
    AND COALESCE(r.n,0) < :per_firm_cap                            -- fairness cap
  ORDER BY COALESCE(r.n,0), j.run_after, j.created_at              -- least-busy firm first
  LIMIT 1 FOR UPDATE OF j SKIP LOCKED)                             -- no double claims
UPDATE jobs SET status='running', attempts=attempts+1, locked_by=:worker,
       lease_until = now() + :lease ...
```

| Setting | Default | Meaning |
|---|---|---|
| `WORKER_CONCURRENCY` | 2 (1 on the demo host) | job threads per worker process |
| `WORKER_POLL_SECONDS` | 1.0 | idle poll interval |
| `JOB_LEASE_SECONDS` | 300 | a job whose worker stops renewing is reclaimable after this |
| `JOB_MAX_ATTEMPTS` | 3 | total attempts, then FAILED (no infinite retry) |
| `JOB_RETRY_BASE_SECONDS` | 15 | backoff = 15 s × 2^(attempt − 1) → 15 s, 30 s |
| `PER_FIRM_MAX_RUNNING` | 1 | at most this many running jobs per firm |

**Leases.** Every write transaction of a stage starts with `assert_lease`: an
`UPDATE jobs SET lease_until = … WHERE id = :j AND locked_by = :me AND status = 'running'`.
If it updates no row, another worker has reclaimed the job and this worker stops without
writing (`LeaseLost`). Long stages also renew the lease from a heartbeat callback. The worker
process writes `worker_heartbeats` every 5 s.

**What survives a restart.** Everything except the in-flight stage of each running job: the
document, its bytes, completed stage outputs and checkpoints (`documents.completed_stages`),
and the job row. After the lease expires another worker (or the restarted one) reclaims the
job; the interrupted run counts as an attempt (`LEASE_EXPIRED_RECLAIMED` event).

## 5. Runner, retry and failure classification (`backend/app/jobs/runner.py`)

```
claim → for each stage not in completed_stages:
          load (short read txn) → compute (no DB txn open) →
          txn: assert lease, replace stage output, add stage to completed_stages
      → publish txn: assert lease, document READY, job succeeded, clients.index_version + 1
```

| Exception | Effect |
|---|---|
| `PermanentError` (e.g. `UNREADABLE_FILE`, `ENCRYPTED_PDF`, `TOO_MANY_PAGES`) | document FAILED immediately, `failed_stage` = stage's kind, no retries |
| `TransientError` or any unexpected exception, attempts left | job back to `queued` with `run_after = now() + backoff`; document QUEUED; `RETRY_SCHEDULED` event |
| same, no attempts left | document FAILED (`failed_stage` = EXTRACTION or INDEXING), job failed |
| `LeaseLost` | roll back, stop quietly (the job belongs to another worker) |

A worker thread never dies on a job error or a database error: it logs, backs off and polls
again.

**Manual retry** (`POST …/retry`): only FAILED documents whose `error_code` is not in
`NON_RETRYABLE_CODES` (`UNREADABLE_FILE, ENCRYPTED_PDF, EMPTY_DOCUMENT, TOO_MANY_PAGES,
IMAGE_TOO_LARGE`). It resets attempts, clears any injected fault and resumes from the first
incomplete stage.

**Simulated transient error** (demonstration of recovery): with `ENABLE_FAULT_INJECTION=true`
(off in production), an upload may carry `simulate_failure=<stage>:<transient|permanent>:<n>`.
`index:transient:1` fails the index stage on attempt 1 and the automatic retry succeeds;
`index:transient:3` exhausts retries → FAILED (INDEXING) → manual retry succeeds. Tests:
`test_transient_indexing_failure_recovers_automatically`, manual-retry tests in
`tests/test_jobs.py`.

## 6. Idempotency

| Operation | Why repeating it is safe |
|---|---|
| upload of the same bytes | `UNIQUE (client_id, sha256)` → existing document returned |
| claim | `SKIP LOCKED` + lease; one job per document |
| stage write | each stage **replaces** its own output for the document (delete + insert in the same transaction as the checkpoint); a partial write rolls back entirely |
| index stage | replaces all chunks of the document in one transaction (`test_reindexing_replaces_chunks_and_a_failed_partial_write_leaves_no_trace`) |
| publish | READY, job succeeded and `index_version + 1` in one transaction, guarded by the lease |
| retry after a partial write | resumes from the first stage not in `completed_stages`; reaches the same final state (`test_partial_write_failure_rolls_back_and_retry_gives_the_same_state`) |

## 7. Extraction pipeline (`backend/app/extraction/`)

| Stage | What happens |
|---|---|
| `inspect` | open the file (PyMuPDF for PDFs, Pillow for images); page count, size, encryption, limits; per page decide the method |
| `extract` | per page, 1-based: **text layer** when the page has ≥ 20 selectable characters (words + boxes from PyMuPDF; reading order rebuilt from geometry; ruled/aligned tables via `find_tables`, header and summary rows typed, tables continuing across pages linked). **OCR** otherwise: render at 300 DPI (small scans upscaled toward ~300 DPI, max 2.5×), orientation from Tesseract OSD with a trial-OCR fallback, Tesseract words with confidence. **Mixed** pages keep the text layer and OCR only image regions without text (≥ 5 % of the page). |
| legibility | each OCR line is `clear` (≥ 80 confidence), `uncertain` (40–80, shown as `[?text]`), `illegible` (< 40, shown as `[illegible]`), or `needs_review` (uncertain and contains digits). Ink that OCR did not read (handwriting, marks) is detected separately and flagged. A page with mean confidence < 90 or > 25 % flagged lines gets a `LOW_OCR_QUALITY` warning. **Nothing is guessed.** |
| optional vision | an external vision provider can give a second reading of flagged regions (≤ 8 per page). Off by default; a disagreement keeps `needs_review`; failure → `VISION_UNAVAILABLE` warning, document still READY. |

Page output (`practicedesk.page_layout/1`, stored in `document_pages.layout`): lines with
text, status, source (`text_layer` / `ocr`), confidence, words, bbox; tables with header and
rows; flagged regions with bbox and reason. **Coordinates**: `bbox = [x0, y0, x1, y1]`
normalised 0–1, origin at the top-left of the page image served by `…/pages/{n}/image`
(after rotation), so a highlight is resolution-independent.

## 8. Structured output (`backend/app/structuring/`, contract `practicedesk.structured/1`)

| Part | Rules |
|---|---|
| Classification | invoice, credit_note, gst_registration, agreement, notice, register, other — from title/body/structure signals (never the filename), with a confidence; low confidence → warning |
| Fields | invoice number, date, currency, … via label synonyms, then title/header row; conflicting candidates or ambiguous day/month → `needs_review` |
| Parties | seller, bill-to, ship-to, manufacturer, GST registrant are **separate** objects, each with its own name, GSTIN and evidence; a GSTIN is never copied between parties and a seller is never assumed to be the manufacturer |
| GSTIN | 15-character format check by position (digits / letters) with OCR-confusion hints (`O`/`0`, `S`/`5`, `I`/`1`); a failing value is kept **as read** with `needs_review`; never auto-corrected |
| Line items | header-synonym column mapping on extracted tables (or the header row on scanned pages): description, quantity, unit price, amount (+ SKU, HSN, UOM, tax rate); unmapped cells kept in `raw_cells`; subtotal/tax/total/charge rows are not items; tables continuing across pages are joined |
| Missing vs zero | missing/unreadable → `null`; printed `0.00` → `"0.00"`; Decimal strings in JSON |
| Credit notes | negative values and parentheses kept; original invoice reference extracted |
| Reconciliation | Decimal checks: qty × unit price vs amount; Σ rows vs subtotal; subtotal + tax + charges vs total; page subtotal vs that page's rows. A mismatch is a warning with `check_type`, `calculated`, `displayed`, `difference` and evidence; **values are never changed**. A check is skipped (not failed) when an input is missing. |
| Register | kept as a register (sections and row counts), not forced into the invoice schema |
| Model fallback | optional; a model-proposed value is accepted only if the cited source lines contain it |

## 9. Evidence representation

Every field, line item, party and warning carries an `evidence` object:

```json
{"document_id": "…", "page_no": 1, "line_ids": ["p1-l12"], "bbox": [0.08, 0.31, 0.52, 0.33],
 "source_text": "Invoice No.: NST-441", "status": "clear"}
```

The UI turns `page_no` + `bbox` into a highlight on `…/pages/{page_no}/image`; `line_ids`
point into the page layout and transcription (`…/pages/{page_no}`).
