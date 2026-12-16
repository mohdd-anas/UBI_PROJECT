# Requirements checklist

Source of truth: *UBI SDE Take-Home — Practice Desk* brief. Status is based only on
what automated tests or a recorded manual run demonstrate.

Legend: **DONE** (implemented + tested) · **PARTIAL** (some of it works; gap stated) · **TODO**

Last updated: Phase 4 (structured document / invoice extraction and reconciliation).

## Temporary development behaviour (must be removed before submission)

> **READY currently means "every pipeline stage ran", not "searchable".**
> `inspect`, `extract` (Phase 3) and `structure` (Phase 4) are real: READY now also means
> structured fields, line items and reconciliation warnings are stored and inspectable.
> Only the `index` stage (Phase 5) is still a placeholder (`implemented=False` in
> `backend/app/jobs/stages.py`). While any placeholder exists, `PIPELINE_SEARCHABLE` is `False` and the status API reports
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
| Server-side boundaries for extracted pages, layout, page images, extraction export | DONE | `tests/test_extraction_api.py` (other firm, unassigned, assigned, client user, swapped client ID, unauthenticated) |
| Server-side boundaries for structured extraction (`/structured`, export) | DONE | `tests/test_structured_api.py` (assigned, owner, client user → 200; unassigned, other firm → 403; swapped client ID → same 403 as a missing ID; no session → 401) |
| Server-side boundaries for chat history, search, citation links | TODO (features not built; same dependency will be used) | route-guard test covers new routes automatically |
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

| Requirement | Status | Evidence |
|---|---|---|
| Accept PDF/PNG/JPEG incl. 24-page agreement; unfamiliar layouts | DONE | `test_24_page_agreement`, `test_unfamiliar_credit_memo_layout`, `test_long_landscape_register_keeps_every_row` |
| Page-by-page transcription in reading order, 1-based pages | DONE | `test_page_numbers_are_one_based_and_in_order`, `test_reading_order_follows_the_page_not_the_content_stream`, skewed-scan row test |
| Meaningful column order preserved | DONE (TAB between columns; ruled tables as rows) — two side-by-side *prose* columns are read row by row (documented trade-off) | `test_scanned_pdf_is_ocred_with_word_confidence`, fixture timber row test |
| Tables: headers, rows, totals, repeated headers across pages | DONE for digital PDFs with ruled/aligned tables (PyMuPDF); summary rows typed separately from items | `test_ruled_table_structure_continuation_and_summary_rows`, `test_173_row_landscape_register` (173/173 rows) |
| Tables on scanned pages | PARTIAL — rows and column order are kept as TAB-separated lines with word boxes; no cell grid yet (Phase 4 structures invoice rows from this) | timber fixture tests |
| OCR on scanned pages, PNG, JPEG, scanned PDF | DONE (Tesseract, word confidence, upscaling of small scans) | OCR tests + fixture tests |
| Rotated images | DONE (Tesseract OSD; trial-OCR fallback when OSD fails or is unsure) | `test_rotated_photo_is_detected_and_corrected` (90/180/270), `test_orientation_fallback_when_osd_fails`, rotated JPEG fixture |
| Mixed pages (text layer + image regions) | DONE — only image regions without selectable text are OCRed | `test_mixed_page_keeps_text_layer_and_ocrs_only_the_image_region`, `test_digital_pdf_uses_text_layer_without_ocr` |
| Readable handwritten annotation recognised | PARTIAL — Tesseract reads some handwriting (e.g. "hold for review" on the timber scan); the rest is flagged. The optional vision provider interface exists but no real provider is implemented yet | fixture tests |
| Ambiguous / illegible flagged, never guessed | DONE — clear / uncertain / illegible / needs_review per line; unread ink (marks OCR skipped) flagged; low-quality page warning | `test_unreadable_marks_are_flagged_not_guessed` (3 placements), legibility unit test, `LOW_OCR_QUALITY` fixture test |
| Works without paid vision API | DONE — flags + `VISION_UNAVAILABLE` warning, document still READY | `test_no_vision_provider_keeps_flags_and_says_so`, API test |
| Vision second opinion never overrides OCR silently | DONE (stub provider in tests; real provider not implemented) | vision agree/disagree/illegible/error/cap tests |
| Evidence: document ID, 1-based page, bbox, source, confidence, status | DONE for lines, words, table cells and flags (normalised boxes in the served page image's frame) | `test_bboxes_are_normalised_and_point_at_the_ink`, rotated-page test |
| Inspectable transcription, layout, warnings; JSON export | DONE — `/pages`, `/pages/{n}`, `/extraction` (`?download=true`) | `tests/test_extraction_api.py` |
| Original page rendering for the evidence viewer | DONE — `/pages/{n}/image`, rotation applied, authorised | `test_page_image_is_served_upright`, evidence authorization tests |
| Invoice fields, line items, missing ≠ zero, total mismatch reported | DONE — see "Structured extraction" below | `tests/test_structuring.py`, `tests/test_fixture_structuring.py`, `tests/test_structured_api.py` |
| Explain clean text vs dense tables vs difficult images | PARTIAL — module docstring `backend/app/extraction/pipeline.py`; HLD/LLD write-up pending | — |

Known extraction limitations (Phase 3):
- OCR can misread confusable characters with high confidence (e.g. `0`→`O` in an ID on the
  rotated JPEG). These are not flagged by confidence. Phase 4 now catches them for GSTINs
  (format check → `needs_review`, raw value kept, never corrected); other free-text IDs
  (invoice numbers, SKUs) have no format to check against and can still be misread silently.
- Fully handwritten pages: Tesseract misreads some words with high confidence. The page is
  marked `quality: low` with a `LOW_OCR_QUALITY` warning, but individual misread words can
  still look "clear".
- Tesseract versions differ slightly (local 5.5.4 vs Docker 5.5.0): flag counts on handwritten
  pages vary by a few regions between them.
- Digital table detection relies on PyMuPDF; it is CPU-heavy on a 1-CPU host (see timings).

## Structured extraction and reconciliation (Phase 4; part of extraction 20%)

| Requirement | Status | Evidence |
|---|---|---|
| Document classification (invoice, credit_note, gst_registration, agreement, notice, register, other) with honest confidence; no filename use | DONE — deterministic title/body/structure signals, each recorded; `low` confidence → warning | `test_classification_from_title` (6 types), `test_classification_unknown_is_other_low`, `test_classification_ignores_filename`, fixture `test_document_types` |
| Invoice number, date, currency | DONE — label synonyms first, then title/header row; conflicting candidates or ambiguous d/m → `needs_review` | synthetic + fixture tests (number not confused with PO / dispatch / ack / delivery refs) |
| Seller, bill-to, ship-to, manufacturer, GST registrant kept separate, each with own name/GSTIN/evidence | DONE — headed blocks by column, inline labels, explicit `Manufacturer:` labels; no GSTIN copying, no seller = manufacturer inference | `test_seller_and_different_manufacturer_...`, `test_same_named_manufacturer_still_gets_no_seller_gstin`, `test_no_manufacturer_printed_means_none_not_seller`, fixtures C/D/F |
| Line items (description, quantity, unit price, amount; SKU/HSN/UOM/tax rate kept) from unfamiliar tables | DONE — header-synonym column mapping on Phase 3 tables; header-row column mapping on scanned pages; raw cells kept | `test_header_synonyms`, `test_reordered_columns_and_unusual_label_placement`, fixture A/B/G |
| Summary rows (subtotal / tax / total / charges) excluded from items; tables continuing across pages | DONE | `test_summary_rows_are_not_line_items_and_multi_page_table_continues`, `test_charge_row_inside_grid_is_a_charge_not_an_item`, fixture A (30 items over 2 pages) |
| Missing ≠ zero | DONE — `None`/SQL `NULL` for missing or unreadable; printed `0.00` stays `0` | `test_missing_or_unreadable_amount_is_none_not_zero`, `test_genuine_printed_zero_stays_zero`, `test_missing_is_null_and_zero_is_zero_in_the_database` |
| Credit notes: negative values, original invoice reference | DONE — signs and parentheses preserved, never flipped | `test_credit_note_keeps_negative_values_and_original_reference`, fixture E |
| GSTIN format validation without auto-correction (0/O, 1/I, 5/S …) | DONE — position-specific problems, raw kept, `needs_review` + warning; checksum mismatch is info only | GSTIN tests, `test_rotated_jpeg_gstin_kept_as_read_and_flagged` |
| Decimal reconciliation: qty × price, rows vs subtotal, subtotal + tax + charges vs total, page subtotal vs page rows; skip when inputs missing; never change values | DONE — warnings carry check type, calculated, displayed, difference, evidence | reconciliation tests, fixture B (75.00), G (3,240 vs 3,250), H (page subtotal ≠ total) |
| Evidence for every field and item: document, 1-based page, line ids, bbox, source text, status | DONE — navigable to `/pages/{n}` and `/pages/{n}/image` | `test_evidence_anchors_point_at_the_value_on_its_page`, `test_structured_endpoint_contract` |
| Model-assisted fallback validated against cited lines; unsupported values discarded | DONE (interface + validation; stub provider in tests; **no real provider implemented**) | `test_model_field_accepted_only_when_cited_lines_contain_it`, `test_model_field_rejected_when_unsupported_by_cited_lines`, `test_provider_failure_does_not_fail_structuring` |
| Works without a paid LLM | DONE — deterministic extraction; unresolved fields `FIELD_MISSING` | `test_without_provider_structuring_still_works` |
| Register kept as a register (not forced into invoice schema) | DONE — row counts per section column (B2B 119 / CREDIT 21 / AMEND 20 / B2C 13), tables preserved | `test_register_keeps_its_own_structure` |
| Stable JSON contract `practicedesk.structured/1`; included in `/extraction` export | DONE | `test_structured_endpoint_contract`, `test_export_includes_structured` |
| Stored in tenant-scoped tables (NUMERIC money, composite FKs) | DONE — migration `0005` | `test_structured_rows_carry_the_documents_tenant` |
| Idempotent; retry after partial write reaches the same state | DONE | `test_structuring_twice_does_not_duplicate`, `test_partial_write_failure_rolls_back_and_retry_gives_the_same_state` |
| Ambiguity → READY + warnings; real errors → retry policy → FAILED (EXTRACTION) | DONE | `test_ambiguous_document_is_ready_with_warnings_not_failed`, transient/permanent structure fault tests |

Known structuring limitations (Phase 4):
- Scanned tables whose header row OCR misses some titles (e.g. the timber scan's page-1
  header lost "SKU", "HSN" and "GST" to the dark header band): those cells are kept in
  `raw_cells.unassigned` instead of being assigned to a guessed column.
- Party blocks are recognised from headings/labels (`Supplier`, `Bill to`, `Consignee`,
  `Manufacturer:` …). An issuer printed only as an unlabelled letterhead is taken from the
  first plain line of page 1 and marked `uncertain`.
- Numeric day/month dates (`05/11/2026`) are read day-first (Indian convention) and marked
  `needs_review` when both readings are possible.
- Free-text identifiers (invoice numbers, SKUs) have no format to validate, so an OCR
  confusion in them is not detected.
- The mixed receiving packet is typed `register` (its title says "handwritten register");
  its checklist table is kept as a register table. Defensible, but `other` would also be.
- The register summary counts rows per section; individual register rows are not mapped
  into a typed schema (out of scope for Phase 4 as agreed).
- Review flags on handwritten rows vary slightly between Tesseract versions (local 5.5.4 vs
  Docker 5.5.0); the reconciliation outcomes (75.00, 10.00, NULL totals) are identical.

## Retrieval, citations, no-answer (weight 15%) — all TODO (Phases 5–6)

Chat over READY documents in the selected client · one document or all · party separation ·
buried clause in the 24-page agreement · "Not found in the indexed documents" · conflicts shown ·
repeat-query reuse with HIT/MISS and invalidation · open original evidence.

## Deployment, tests, HLD/LLD (weight 20%)

| Requirement | Status |
|---|---|
| Repeatable automated tests | DONE so far (250 tests; 25 of them need the local fixture folder and skip without it) |
| Extraction and structuring timings recorded for capacity planning | DONE — `evaluation/extraction_timings.py`; numbers below |
| Live demo URL | TODO — host not chosen (Hugging Face Docker Spaces ruled out: paid plan + outbound DB port blocked) |
| Public repo, README, API contract, `.env.example` | PARTIAL — `.env.example` done |
| HLD/ and LLD/ folders | TODO |
| Evaluation with ≥ 6 repeatable checks | TODO |

## Extraction timings (Phase 3, measured 2026-12-16)

`evaluation/extraction_timings.py`, production Docker image, `--cpus=1 --memory=1g` (Apple M-series host, arm64):

| document | pages | method | total | per page |
|---|---|---|---|---|
| clean digital invoice | 2 | text layer | 7.6 s | 3.8 s |
| 173-row register (landscape) | 7 | text layer | 17.1 s | 2.4 s |
| long agreement | 24 | text layer | 40.2 s | 1.7 s |
| scanned PDF with handwriting | 2 | OCR | 10.1 s | 5.1 s |
| scanned PNG | 1 | OCR | 1.8 s | 1.8 s |
| rotated JPEG | 1 | OCR (+ orientation) | 5.3 s | 5.3 s |
| mixed packet | 2 | text layer + OCR | 5.1 s | 2.6 s |
| synthetic unfamiliar credit memo | 2 | text layer | 2.7 s | 1.4 s |

Unrestricted (8 cores): 0.1–0.5 s per digital page, 1.2–3.2 s per OCR page. Most digital-page
time is PyMuPDF `find_tables`, which scales with the CPU quota (0.6 s → 2.8 s on the first
page going from unrestricted to 1 CPU). Capacity assumption for the HLD: ~2 s per digital page
and ~5 s per scanned page per CPU.

## Structuring timings (Phase 4, measured 2026-12-16)

Same script and image, `--cpus=1 --memory=1g`. Structuring runs on the stored layout (no OCR,
no model calls), so it is additional to the extraction times above:

| document | type | line items | structuring |
|---|---|---|---|
| clean digital invoice (2 pages) | invoice | 30 | 10 ms |
| 173-row register (7 pages) | register | 0 | 29 ms |
| long agreement (24 pages) | agreement | 0 | 67 ms |
| scanned PDF with handwriting (2 pages) | invoice | 24 | 9 ms |
| scanned PNG | invoice | 3 | 3 ms |
| rotated JPEG | invoice | 16 | 5 ms |
| mixed packet | register | 0 | 6 ms |
| synthetic credit memo | credit_note | 4 | 89 ms (first call in process: import warm-up) |

Capacity assumption: structuring is < 1 % of processing time; extraction dominates.
