# Requirements checklist

Source of truth: *UBI SDE Take-Home — Practice Desk* brief. Status is based only on
what automated tests or a recorded manual run demonstrate.

Legend: **DONE** (implemented + tested) · **PARTIAL** (some of it works; gap stated) · **TODO** · **NOT REQUIRED**

Last updated: final submission preparation (2026-12-17). The final matrix is directly below;
the per-phase sections after it keep the detailed evidence.

## Final requirement matrix (brief → status)

| # | Requirement (brief) | Status | Evidence |
|---|---|---|---|
| T1 | Firm = tenant, isolated from other firms (**required**) | DONE | `tests/test_tenant_isolation.py`, `test_documents_access.py`, composite FKs (`LLD/data-model.md`), evaluation 16 |
| T2 | Solo accountant can create a one-person practice; signup never grants another firm | DONE (API) | `test_signup_creates_a_new_one_person_practice`, `test_signup_never_joins_an_existing_firm` |
| T3 | Owner/admin create client workspaces and assign accountants; invite people | DONE (API) / PARTIAL (no UI screens) | `test_only_owner_or_admin_manages_clients_and_members`, invite tests; UI uses seeded memberships (allowed by the brief) |
| T4 | Accountants switch among assigned clients; client users only in their own workspace (**required**) | DONE | access matrix, `test_client_user_belongs_to_one_workspace`, UI switcher, evaluation 17 |
| T5 | Batches; up to 50 PDFs per client; PNG and JPEG | DONE | `test_batch_upload_of_pdf_png_jpeg`, `test_workspace_pdf_limit` |
| T6 | Active firm and client clear in the UI | DONE | top bar; walkthrough |
| T7 | Server-side boundaries for files, status, extracted data, chat history, search, exports, citation links | DONE | `test_extraction_api.py`, `test_structured_api.py`, `test_query_api.py`, `test_route_guards.py`, evaluation 16/17/20 |
| T8 | Switching clients does not reuse chat context | DONE | `test_switching_clients_does_not_carry_evidence`, `test_follow_up_is_bound_to_user_and_client`; UI remounts the workspace |
| E1 | Accept PDF/PNG/JPEG incl. 24-page agreement; unfamiliar layouts; documented limits; clear rejections | DONE | evaluation 1–5, 13; `test_unfamiliar_credit_memo_layout`; README limits |
| E2 | Page-by-page transcription, reading order, column order, table headers/rows/totals | DONE (scanned tables: rows + column order, no cell grid) | evaluation 1, 5; extraction tests |
| E3 | Legible text on scanned and mixed pages; readable handwritten annotation | DONE / PARTIAL (handwriting partly read, rest flagged) | evaluation 2–4; limitation in `evaluation/results.md` |
| E4 | Ambiguous / illegible regions flagged, not guessed | DONE | `test_unreadable_marks_are_flagged_not_guessed`, evaluation 3 |
| E5 | Invoice vendor, number, date, currency, line items, total; missing ≠ zero; mismatch reported not corrected | DONE | evaluation 6–8 |
| E6 | Evidence: document id, 1-based page, bbox/anchor; inspectable transcription, structured data, warnings; JSON export | DONE | `/pages`, `/structured`, `/extraction`; evidence viewer |
| E7 | Explain clean text vs dense tables vs difficult images; when external steps run and how failures are handled | DONE | `HLD/README.md` §5, `LLD/processing.md` §7 |
| B1 | Upload acknowledged with stable id before processing; Queued/Processing/Ready/Failed; extraction vs indexing failure | DONE | `test_valid_upload_returns_stable_ids_immediately_without_processing`, `tests/test_jobs.py` |
| B2 | Previously indexed docs searchable while new ones process; new doc searchable when ready; no incomplete index | DONE | evaluation 15 |
| B3 | Same bytes → no duplicate searchable record; same filename ≠ same document; safe retry after partial writes | DONE | evaluation 11–12; idempotency tests |
| B4 | Broken file / failed step does not block others; one safe recovery path; persistence, retry limits, restart documented; no infinite retry | DONE | evaluation 13–14; `LLD/processing.md` |
| S1 | HLD: assumptions (users, inflow, queries), what scales separately, backlog/slow-query detection, OCR fairness, slow/unavailable dependencies, storage/indexing/cost trade-offs | DONE | `HLD/production-scale.md` |
| R1 | Chat over READY documents of the selected client in the authorised firm; answer + passage + section/context + navigable document/page citation; one document or whole workspace | DONE | evaluation 9, 20–22; `test_document_filter_must_belong_to_the_authorized_client` |
| R2 | Bill-to, seller, manufacturer, GST registrant separated; unestablished relationship/GSTIN → say so | DONE | evaluation 21–22; `test_manufacturer_gstin_alone_is_not_found` |
| R3 | Buried clause found at clause level with context; not the whole agreement as context | DONE | evaluation 9 |
| R4 | "Not found in the indexed documents"; conflicts/amendments shown with citations | DONE | evaluation 10, 23 (limitations L1–L3 documented in `evaluation/results.md`) |
| R5 | Reuse on the search path: reuse vs fresh visible; scope, key, size/lifetime; invalidation on index/filter/model change; no stale evidence | DONE | evaluation 18–19; `LLD/retrieval.md` §7 |
| R6 | Simple way to open original evidence; upload, job status, inspect extraction, search, view evidence | DONE | UI evidence viewer; walkthrough |
| D1 | Demo: selectable + scanned invoice; long-agreement clause + one unanswered query; upload while querying; duplicate; bad file; two firms, ≥ 2 clients; steel question in Juniper and Meridian; denials; one firm queries while another processes | DONE | `scripts/demo_walkthrough.md` (23 steps), evaluation |
| D2 | ≥ 6 repeatable checks with input / expected / observed / note; one limitation; repeat-query reuse check | DONE | `evaluation/results.md` (24 checks) |
| X1 | Live demo URL usable without installing anything | DONE | Render Free + Neon (cold start after idle) |
| X2 | Public repo with source, dependency setup, config example without secrets, README, API/output contract, test instructions, local commands | DONE | `README.md`, `.env.example`, `LLD/api.md`, `backend/uv.lock`, `frontend/package-lock.json` |
| X3 | Top-level `HLD/` with system diagram (upload, processing, indexing, chat, firm/client boundaries), scale assumptions, signals, capacity, limits, costs | DONE | `HLD/` |
| X4 | Top-level `LLD/` with API contracts, data model, access checks, job states, retry and dedup rules, citation mapping, upload-to-search sequence | DONE | `LLD/` |
| X5 | Evidence and evaluation + implementation note | DONE | `evaluation/results.md`, `HLD/README.md` §5, `LLD/` |
| X6 | No credentials in the repository; tools/APIs disclosed in README | DONE | secret scan of tree and history; README "External tools and APIs" |
| N1 | Billing / subscriptions; paid accounts; GPU | NOT REQUIRED | brief |

Remaining PARTIAL items (accepted, documented): firm administration has API endpoints and tests
but no UI screens (T3); handwriting is partly read and otherwise flagged (E3); scanned tables are
kept as rows with column order rather than a cell grid (E2).

## READY semantics (final since Phase 5)

> `QUEUED → PROCESSING (EXTRACTING → STRUCTURING → INDEXING) → READY | FAILED`.
> READY is set **only** by the publish step after the index stage committed its chunks and
> embeddings, in one transaction with the client's `index_version` bump. Every retrieval
> statement joins `documents` and filters `status = 'READY'` together with `firm_id` and
> `client_id`, so chunks of a document that is not READY (queued, failed, or being
> reprocessed) are never returned even if they exist. The Phase 2–4 temporary state
> (READY but `searchable: false`) is gone: `PLACEHOLDER_STAGES == []`, `PIPELINE_SEARCHABLE`.
> Tests: `test_ready_means_indexed_and_searchable`, `test_document_is_not_ready_when_indexing_has_not_succeeded`,
> `test_only_ready_documents_are_searchable`, `test_failed_indexing_keeps_older_documents_searchable`.

## Tenancy and access control (weight 20%; cross-firm isolation is pass/fail)

| Requirement | Status | Evidence |
|---|---|---|
| Firm is a tenant; firms isolated | DONE | `tests/test_tenant_isolation.py` access matrix |
| Solo accountant can create a one-person practice | DONE | `test_signup_creates_a_new_one_person_practice` |
| Signup never grants access to someone else's firm | DONE | `test_signup_never_joins_an_existing_firm` |
| Owner/admin create client workspaces and assign accountants | DONE | `test_only_owner_or_admin_manages_clients_and_members`, assignment tests |
| Invite people | DONE (API; link shown to admin, no email sending) | `test_auth_and_invites.py` |
| Accountants switch among assigned clients only | DONE (API) | `test_client_list_shows_only_accessible_clients` |
| Client users upload/chat only in their own workspace | DONE (API and UI) | `test_client_user_belongs_to_one_workspace`, document access tests, query route uses the same client dependency |
| Server-side boundaries for files and status | DONE | `tests/test_documents_access.py` |
| Server-side boundaries for extracted pages, layout, page images, extraction export | DONE | `tests/test_extraction_api.py` (other firm, unassigned, assigned, client user, swapped client ID, unauthenticated) |
| Server-side boundaries for structured extraction (`/structured`, export) | DONE | `tests/test_structured_api.py` (assigned, owner, client user → 200; unassigned, other firm → 403; swapped client ID → same 403 as a missing ID; no session → 401) |
| Server-side boundaries for chat history, search, citation links | DONE | `tests/test_query_api.py`: `test_unassigned_and_other_firm_users_cannot_query`, `test_document_filter_must_belong_to_the_authorized_client`, `test_citation_links_open_only_for_authorized_users`, `test_history_lists_only_own_queries_in_this_client`, `test_search_sql_is_scoped_to_firm_and_client`; route-guard test |
| Unassigned same-firm member denied a client link | DONE | access matrix |
| Other-firm member denied a client link | DONE | access matrix |
| Switching clients does not reuse chat context | DONE — no conversation memory is fed to the answerer; an optional `follow_up_to` must be the caller's own query in the same client | `test_follow_up_is_bound_to_user_and_client`, `test_switching_clients_does_not_carry_evidence` |
| Active firm and client clear in the UI | DONE — top bar always shows firm, role and client; the client switcher lists only authorized clients; switching remounts the workspace (no state carried over); a client id in the URL that the user cannot access is ignored | walkthrough steps 1, 2, 15, 18 — `scripts/demo_walkthrough.sh` (report: `evaluation/output/walkthrough/walkthrough-report.md`) |

## Upload and background processing (weight 25%)

| Requirement | Status | Evidence |
|---|---|---|
| Accept PDF, PNG, JPEG; batches | DONE | `test_batch_upload_of_pdf_png_jpeg` |
| Type from bytes, not extension | DONE | `test_type_is_detected_from_bytes_not_extension` |
| Documented limits; reject unsupported/oversized/unreadable clearly | DONE (limits in `backend/app/config.py`, README and `LLD/processing.md`) | upload + job failure tests |
| Up to 50 PDFs per client workspace | DONE | `test_workspace_pdf_limit` |
| Stable document/job ID without waiting for processing | DONE | `test_valid_upload_returns_stable_ids_immediately_without_processing` |
| Status Queued / Processing / Ready / Failed; extraction vs indexing failure | DONE | `tests/test_jobs.py` |
| Same bytes in a workspace → no duplicate record/job | DONE | dedup tests |
| Same filename, different bytes → new document | DONE | `test_same_filename_different_bytes_is_a_new_document` |
| Retry safe even after partial writes | DONE | checkpoint + idempotent stage tests |
| Broken file fails without blocking other jobs | DONE | `test_corrupt_file_fails_in_extraction_without_retry_and_without_blocking_others` |
| Demonstrated recovery after simulated transient error | DONE | `test_transient_indexing_failure_recovers_automatically`, manual retry test |
| Bounded retries; persistence; restart behaviour | DONE (`LLD/processing.md` §4–5) | lease / crash / restart tests |
| Fairness: one busy firm cannot starve others | DONE (soft per-firm cap) | `test_busy_firm_does_not_starve_another_firm` |
| Previously indexed docs stay searchable while new ones process | DONE | `test_only_ready_documents_are_searchable`, `test_failed_indexing_keeps_older_documents_searchable` |
| New document searchable when ready; never serve incomplete index | DONE | `test_only_ready_documents_are_searchable` (B QUEUED → not returned; B READY → returned; B back to PROCESSING → hidden though chunks exist), `test_reindexing_replaces_chunks_and_a_failed_partial_write_leaves_no_trace` |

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
| Explain clean text vs dense tables vs difficult images | DONE — `HLD/README.md` §5, `LLD/processing.md` §7 | — |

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

## Retrieval, citations, no-answer (weight 15%) — Phase 5

| Requirement | Status | Evidence |
|---|---|---|
| Index stage: evidence-oriented chunks (clauses with section path, table rows with headers, fact cards from validated structured data) | DONE | `test_ready_documents_have_chunks_of_each_kind`, `test_fact_cards_keep_parties_separate_and_carry_evidence` |
| Local embeddings in pgvector (model and chunker version stored) | DONE — FastEmbed `BAAI/bge-small-en-v1.5`, 384 dims | same |
| Keyword search (PostgreSQL full-text) + vector search + exact identifier match, fused with RRF | DONE | `test_search_sql_is_scoped_to_firm_and_client`, fixture exact-GSTIN query |
| Reranker | NOT ADDED — hybrid RRF already ranks the buried clause first on the fixture and the synthetic agreement; no measured benefit to justify it | `test_cedar_buried_clause_outranks_decoys`, `test_buried_clause_outranks_general_and_nearby_decoys` |
| Retrieval scoped to firm + client + READY (+ authorized document) inside SQL | DONE | scope tests; mutation M1/M2 below |
| Ask across the workspace or one READY document | DONE | `test_document_filter_must_belong_to_the_authorized_client`, `test_document_filter_on_a_document_that_is_not_ready` |
| Buried clause in the 24-page agreement outranks decoys | DONE (fixture) | `tests/test_fixture_retrieval.py::test_cedar_buried_clause_outranks_decoys` |
| Party separation (seller / manufacturer / registrant); no borrowed GSTIN | DONE | Juniper + Meridian fixture tests, `test_party_question_names_the_manufacturer_without_borrowing_the_sellers_gstin`, `test_manufacturer_gstin_comes_only_from_a_registration_with_the_same_name` |
| "Not found in the indexed documents." when evidence is insufficient | DONE | `test_absent_information_is_not_found`, `test_manufacturer_gstin_alone_is_not_found`, `test_unrelated_workspace_has_nothing_to_say`, fixture `test_unanswerable_questions` |
| Conflicts / overrides explained, not silently resolved | DONE (extractive answerer) | `test_different_values_without_precedence_are_a_conflict`, `test_specific_clause_with_precedence_answers_and_explains_the_general_rule`, `test_cedar_notice_does_not_state_the_deadline` |
| Server-side grounding: claims citing unretrieved ids, or values absent from the cited text, are rejected | DONE (applies to every provider) | `test_claims_citing_unretrieved_evidence_are_rejected`, `test_values_absent_from_the_cited_evidence_are_rejected`, `test_invented_numbers_are_rejected` |
| Citations: document, 1-based page, section, quote, line ids, bbox, authorized links | DONE (API and evidence viewer UI) | `test_buried_clause_outranks_general_and_nearby_decoys`, `test_citation_links_open_only_for_authorized_users` |
| Safe retrieval trace (no embeddings, in-scope only) | DONE | `test_trace_is_safe` |
| Answer provider behind an interface; deterministic default; optional external model with fallback | DONE (external provider tested with a fake client only; no real call made) | `tests/test_answering.py` provider tests |
| Index idempotency; partial-index retry | DONE | `test_reindexing_replaces_chunks_and_a_failed_partial_write_leaves_no_trace` |
| `index_version` bumped only when a document is published | DONE | `test_index_version_moves_only_when_a_document_is_published` |
| Repeat-query reuse with HIT/MISS and invalidation | DONE — see the Phase 6 section | `tests/test_query_cache.py` |
| Open original evidence in the UI | DONE — evidence viewer loads the page image through the authorized endpoint and highlights the cited region and source lines; field values, warnings, line items and flagged regions open it too | walkthrough steps 7, 10, 16, 18 |
| Document deletion | NOT IMPLEMENTED — no delete route in the prototype. Chunks reference documents with `ON DELETE CASCADE`, so a future delete removes them; re-indexing replaces a document's chunks in one transaction | — |

Mutation checks (each change reverted after the run): removing the READY filter (M1), the
client filter (M2), the unknown-citation check (M3), the `index_version` bump (M4) or the
client binding of follow-ups (M5) each makes at least one Phase 5 test fail.

### Retrieval limitations (honest)

- The deterministic answerer is rule-based. It handles questions about parties (who supplied /
  manufactured, GSTINs) and single-value passage questions (deadlines, dates, amounts,
  identifiers), and quotes evidence verbatim; it does not write fluent prose or combine
  facts across many passages. An external model (optional) would phrase answers better;
  the same grounding validator applies to it.
- Topic matching for party questions uses the goods names on structured invoices; goods
  described with words the question does not use ("steel stock" vs "MS flats") are matched
  only when they share a word.
- "Which entries list X" returns the rows among the top retrieved evidence, not an
  exhaustive listing of every matching register row.
- A GST registrant is linked to a manufacturer only when the legal names match exactly
  after normalisation; anything looser is reported as not found rather than guessed.
- Passage answering embeds candidate sentences per query (~0.1–0.9 s on CPU); retrieval
  itself is 10–25 ms. Repeats are served from the query cache (Phase 6).
- No ANN index (HNSW): each query scans one client's chunks exactly; fine at hundreds to
  thousands of chunks per client, HNSW is the production option.

## Repeat-query reuse (Phase 6; part of retrieval 15%)

What is reused: the final grounded result of `POST /query` (status, answer, claims,
citations, retrieval trace). A HIT skips retrieval, ranking and answer generation.
Storage: PostgreSQL table `query_cache` (migration 0007); code `backend/app/retrieval/cache.py`.

| Requirement | Status | Evidence |
|---|---|---|
| Reuse of repeated work (MISS → HIT, same answer and citations) | DONE | `test_repeat_question_is_a_hit_with_the_same_answer_and_citations` |
| Question normalisation (case, whitespace, trailing punctuation); different question → MISS | DONE | `test_case_whitespace_and_trailing_punctuation_are_normalised` |
| Cache key: SHA-256 over firm, client, index_version, normalised question (+ follow-up text), document filter, retrieval / chunker / embedding / answer-provider:model / answer versions | DONE | `test_cache_key_covers_every_identity_field` |
| Firm/client scope: rows keep firm_id + client_id; lookup checks those columns, not only the hash | DONE | `test_same_question_in_another_client_does_not_hit`, `test_lookup_checks_firm_and_client_columns_not_only_the_hash` |
| Document filter changes identity | DONE | `test_document_filter_is_part_of_the_identity` |
| Retrieval / embedding / chunker / answer-provider / answer version change → MISS | DONE (versions are configuration: `RETRIEVAL_VERSION`, `ANSWER_VERSION`, `EMBED_MODEL`, chunker constant, provider name:model) | `test_version_changes_bypass_earlier_entries`, `test_chunker_and_answer_provider_versions_change_the_key` |
| Index invalidation: a newly READY document bumps index_version → MISS; no stale evidence | DONE | `test_new_ready_document_invalidates_and_no_stale_evidence_is_served`, `test_not_found_is_cached_until_a_relevant_document_is_published`, `test_failed_document_does_not_invalidate` |
| An answer computed while the index changed is not stored | DONE | `test_answer_computed_while_the_index_changed_is_not_stored` |
| Safety net: a HIT is served only if every cited document is still READY in the client (rule: anything that takes a document out of READY must also bump index_version) | DONE | `test_hit_citing_a_document_that_left_ready_is_recomputed`, `test_only_ready_documents_are_searchable` |
| Lifetime: TTL 24 h (`QUERY_CACHE_TTL_SECONDS`); expired rows never HIT | DONE | `test_expired_entries_do_not_hit` |
| Size: at most 500 rows per client (`QUERY_CACHE_MAX_PER_CLIENT`), least recently used removed on write | DONE | `test_size_bound_keeps_the_most_recently_used_entries`, `test_cleanup_is_per_client` |
| HIT / MISS / BYPASS visible in the response (`cache.status`, `index_version`, `cached_at`, `expires_at`, 12-char key prefix) | DONE | contract asserted in `test_repeat_question_is_a_hit_with_the_same_answer_and_citations` |
| Manual bypass `no_cache: true`: recomputes, reports BYPASS, **refreshes** the stored entry | DONE | `test_no_cache_recomputes_and_refreshes_the_entry`; `QUERY_CACHE_ENABLED=false` → always BYPASS, nothing stored (`test_disabled_cache_reports_bypass_and_stores_nothing`) |
| Authorization before lookup (session, client access, document filter) | DONE | `test_a_cached_answer_is_not_served_without_access`, `test_cached_answer_requires_a_session_and_an_authorized_document_filter` |
| Cached citations stay authorized per request | DONE | `test_a_hit_for_one_user_is_served_to_another_authorized_user_of_the_client` |

Mutation checks (each reverted after its run): index_version removed from key and lookup (3 tests fail), lookup by hash only without firm/client columns (1), document filter removed from key (2), expiry ignored (1), no size bound (2), versions removed from key (5).

Cache limitations (honest):
- The cache is per client, not per user: any user authorized for the client gets the same
  answer for the same question (answers contain only that client's evidence). Each user's
  question history is still separate.
- Cleanup runs only when an entry is written for that client; a client that stops asking keeps
  its (unreachable or expired) rows until its next write. A periodic sweep would be the
  production addition.
- A result produced by the external-model fallback path is not cached, so a later request
  can still get the model's answer.
- The embedding version in the key is the configured model name; changing it in a running
  process without a restart and re-index is not a supported operation.

## Reviewer UI (Phase 7)

React + TypeScript single-page app served by the API (`frontend/src`). No UI framework or router
dependency; every call goes to the same-origin API with the session cookie and CSRF header.

| Requirement | Status | Evidence |
|---|---|---|
| Login; firm/client switcher with only authorized clients; active context always visible | DONE | walkthrough 1, 2, 18 |
| Multi-file upload (picker or drag and drop); duplicate / rejected results shown per file | DONE | walkthrough 3, 4 |
| Live statuses QUEUED → EXTRACTING → STRUCTURING → INDEXING → READY / FAILED (polls every 1 s only while work is active) | DONE | walkthrough 3 (sequence recorded per document) |
| Failure stage, error, retry button only when retryable | DONE | walkthrough 17 (non-retryable corrupted PDF); retry path covered by API tests |
| Document inspector: type, fields, separate parties, line items, totals, reconciliation, warnings, needs-review badges, NULL shown as "not found" (never 0) | DONE | walkthrough 5, 6 |
| Page transcription and flagged regions on the page image | DONE | walkthrough 8 |
| JSON export download | DONE (authorized `/extraction?download=true`) | inspector button |
| Ask across all READY documents or one READY document; status, numbered citations, HIT/MISS/BYPASS, collapsible retrieval trace | DONE | walkthrough 9, 11–14, 16 |
| Evidence viewer with bounding-box highlight via the authorized page-image endpoint | DONE | walkthrough 7, 10, 16 |
| Access-denied / error states | DONE — API errors render as alerts; 403 reads "Not found or access denied"; session expiry returns to sign-in | walkthrough 18 |
| Local scripted reviewer walkthrough | DONE — 18 steps, all PASS | `scripts/demo_walkthrough.sh` (report: `evaluation/output/walkthrough/walkthrough-report.md`); guide `scripts/demo_walkthrough.md` |

UI limitations: no automated component tests (the walkthrough is the UI test); no firm-admin
screens (invites, assignments) — those stay API-only; the access-denied demonstration for a
copied link is the API's JSON 403 (the UI itself never offers another client's links).

## Deployment, tests, HLD/LLD (weight 20%)

| Requirement | Status |
|---|---|
| Repeatable automated tests | DONE (341 tests; the `tests/test_fixture_*.py` tests need the local fixture folder and skip without it) |
| Extraction, structuring and retrieval timings recorded for capacity planning | DONE — `evaluation/extraction_timings.py`, `evaluation/retrieval_timings.py`; numbers below |
| Live demo URL | DONE — Render Free web service (Docker) + Neon Free PostgreSQL/pgvector; `docs/DEPLOYMENT.md`; free-tier limits documented |
| Public repo, README, API contract, `.env.example` | DONE — `README.md`, `LLD/api.md`, `.env.example` |
| HLD/ and LLD/ folders | DONE — `HLD/README.md`, `HLD/production-scale.md`, `LLD/*.md` (Mermaid diagrams) |
| Evaluation with ≥ 6 repeatable checks | DONE — 24 checks in `evaluation/results.md` |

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

## Retrieval timings (Phase 5, measured 2026-12-16)

`evaluation/retrieval_timings.py` on the dev database with all fixtures loaded (Juniper 72
chunks, Meridian 237, Cedar 261, OCR lab 28), local Mac, median of 5, deterministic answerer:

| query | retrieval | answer | status |
|---|---|---|---|
| workspace: three suppliers (Juniper) | 12 ms | 0 ms | answered |
| supplier + manufacturer + registration (Meridian) | 14 ms | 0 ms | answered |
| long agreement buried clause (Cedar) | 19 ms | 934 ms | answered |
| exact GSTIN in the 173-row register (Meridian) | 23 ms | 129 ms | answered |
| exact company name (Juniper) | 13 ms | 838 ms | answered |
| unanswerable (Cedar) | 22 ms | 865 ms | not_found |

Embedding model load + first query: ~0.8 s once per process. Party answers use fact cards
(no sentence embedding); passage answers embed the candidate sentences, which dominates.
Indexing cost (chunking + embeddings) is part of the worker run: the 24-page agreement (216
chunks) embeds in about a second locally.

## Query cache timings (Phase 6, measured 2026-12-17)

`evaluation/cache_timings.py` on the dev database (fixtures loaded), local Mac, embedding
model already loaded. "Fresh" is a `no_cache` computation; HIT is the next identical ask.

| question | fresh retrieval | fresh answer | fresh total | HIT total |
|---|---|---|---|---|
| Cedar deadline (passage answer) | 30 ms | 917 ms | 948 ms | 3.0 ms |
| Meridian supplier / manufacturer / GSTIN (party answer) | 34 ms | 0 ms | 34 ms | 1.9 ms |
| Cedar insurance policy number (not found) | 15 ms | 797 ms | 812 ms | 2.4 ms |

A HIT is one indexed UPDATE … RETURNING on `query_cache` plus reading the client's
index_version.

