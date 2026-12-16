# Requirements checklist

Source of truth: *UBI SDE Take-Home — Practice Desk* brief. Status is based only on
what automated tests or a recorded manual run demonstrate.

Legend: **DONE** (implemented + tested) · **PARTIAL** (some of it works; gap stated) · **TODO**

Last updated: Phase 2 (document ingestion and durable background jobs).

## Temporary development behaviour (must be removed before submission)

> **READY currently means "every pipeline stage ran", not "searchable".**
> The `extract` (Phase 3), `structure` (Phase 4) and `index` (Phase 5) stages are
> placeholders (`implemented=False` in `backend/app/jobs/stages.py`). While any
> placeholder exists, `PIPELINE_SEARCHABLE` is `False` and the status API reports
> `searchable: false` for every document, including READY ones.
>
> Final semantics (enforced by the runner today, completed when indexing exists):
> `QUEUED → PROCESSING (EXTRACTING → STRUCTURING → INDEXING) → READY`, where READY is
> set **only** by the final publish step after the index stage succeeds, atomically
> with the client's `index_version` bump. Search (Phase 5) **must** filter
> `documents.status = 'READY'`, and partially indexed documents must never be READY.
> Tests: `test_ready_is_never_searchable_while_pipeline_has_placeholder_stages`,
> `test_document_is_not_ready_when_indexing_has_not_succeeded`.

## Tenancy and access control (weight 20%; cross-firm isolation is pass/fail)

| Requirement | Status | Evidence |
|---|---|---|
| Firm is a tenant; firms isolated | DONE | `tests/test_tenant_isolation.py` access matrix |
| Solo accountant can create a one-person practice | DONE | `test_signup_creates_a_new_one_person_practice` |
| Signup never grants access to someone else's firm | DONE | `test_signup_never_joins_an_existing_firm` |
| Owner/admin create client workspaces and assign accountants | DONE | `test_only_owner_or_admin_manages_clients_and_members`, assignment tests |
| Invite people | DONE (API; link shown to admin, no email sending) | `test_auth_and_invites.py` |
| Accountants switch among assigned clients only | DONE (API) | `test_client_list_shows_only_accessible_clients` |
| Client users upload/chat only in their own workspace | PARTIAL — upload done; chat not built | `test_client_user_belongs_to_one_workspace`, document access tests |
| Server-side boundaries for files and status | DONE | `tests/test_documents_access.py` |
| Server-side boundaries for extracted data, chat history, search, exports, citation links | TODO (those features do not exist yet; same dependency will be used) | route-guard test will cover new routes automatically |
| Unassigned same-firm member denied a client link | DONE | access matrix |
| Other-firm member denied a client link | DONE | access matrix |
| Switching clients does not reuse chat context | TODO (chat) | — |
| Active firm and client clear in the UI | TODO (frontend) | — |

## Upload and background processing (weight 25%)

| Requirement | Status | Evidence |
|---|---|---|
| Accept PDF, PNG, JPEG; batches | DONE | `test_batch_upload_of_pdf_png_jpeg` |
| Type from bytes, not extension | DONE | `test_type_is_detected_from_bytes_not_extension` |
| Documented limits; reject unsupported/oversized/unreadable clearly | DONE (limits in `backend/app/config.py`; README pending) | upload + job failure tests |
| Up to 50 PDFs per client workspace | DONE | `test_workspace_pdf_limit` |
| Stable document/job ID without waiting for processing | DONE | `test_valid_upload_returns_stable_ids_immediately_without_processing` |
| Status Queued / Processing / Ready / Failed; extraction vs indexing failure | DONE (READY semantics temporary — see above) | `tests/test_jobs.py` |
| Same bytes in a workspace → no duplicate record/job | DONE | dedup tests |
| Same filename, different bytes → new document | DONE | `test_same_filename_different_bytes_is_a_new_document` |
| Retry safe even after partial writes | DONE | checkpoint + idempotent stage tests |
| Broken file fails without blocking other jobs | DONE | `test_corrupt_file_fails_in_extraction_without_retry_and_without_blocking_others` |
| Demonstrated recovery after simulated transient error | DONE | `test_transient_indexing_failure_recovers_automatically`, manual retry test |
| Bounded retries; persistence; restart behaviour | DONE (doc in LLD pending) | lease / crash / restart tests |
| Fairness: one busy firm cannot starve others | DONE (soft per-firm cap) | `test_busy_firm_does_not_starve_another_firm` |
| Previously indexed docs stay searchable while new ones process | TODO (search) | — |
| New document searchable when ready; never serve incomplete index | PARTIAL — READY only after all stages (enforced); search not built | READY-semantics tests |

## Extraction and evidence (weight 20%)

| Requirement | Status |
|---|---|
| Page-by-page transcription in reading order | TODO (Phase 3) |
| Tables: headers, rows, totals preserved | TODO (Phase 3) |
| OCR for scanned / mixed pages; handwriting flagged, not guessed | TODO (Phase 3) |
| Invoice fields, line items, missing ≠ zero, total mismatch reported | TODO (Phase 4) |
| Evidence: document ID, 1-based page, bbox/text anchor | TODO (Phase 3) |
| Inspectable transcription/structured data/warnings; JSON export | TODO (Phase 3/4) |
| Explain clean text vs dense tables vs difficult images | TODO (Phase 3 + docs) |

## Retrieval, citations, no-answer (weight 15%) — all TODO (Phases 5–6)

Chat over READY documents in the selected client · one document or all · party separation ·
buried clause in the 24-page agreement · "Not found in the indexed documents" · conflicts shown ·
repeat-query reuse with HIT/MISS and invalidation · open original evidence.

## Deployment, tests, HLD/LLD (weight 20%)

| Requirement | Status |
|---|---|
| Repeatable automated tests | DONE so far (96 tests) |
| Live demo URL | TODO — host not chosen (Hugging Face Docker Spaces ruled out: paid plan + outbound DB port blocked) |
| Public repo, README, API contract, `.env.example` | PARTIAL — `.env.example` done |
| HLD/ and LLD/ folders | TODO |
| Evaluation with ≥ 6 repeatable checks | TODO |
