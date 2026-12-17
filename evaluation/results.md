# Evaluation results

Repeatable checks across extraction, structuring, background processing, retrieval, caching and
access control. **Every "Observed" value below was produced by running the code in this
repository on 2026-12-17**; nothing is copied from expectations.

## How to reproduce

Prerequisites: `docker compose up -d db` (PostgreSQL 16 + pgvector), `uv`, Tesseract, and the
supplied fixtures unzipped to `./UBI_SDE_Dense_Demo_Fixtures` (not committed; set
`FIXTURES_DIR` to use another path).

```bash
cd backend
uv run pytest -q                                    # all automated checks (fixture tests skip without fixtures)
uv run pytest -q ../tests/test_fixture_extraction.py ../tests/test_fixture_structuring.py \
                 ../tests/test_fixture_retrieval.py # only the supplied-fixture evaluation

# The same official questions against a dev database, printed for reading:
uv run alembic upgrade head && DEMO_PASSWORD='choose-one' uv run python -m app.seed
uv run python ../evaluation/load_fixtures.py        # upload + process every fixture with the real worker code
uv run python ../evaluation/official_questions.py   # answers, statuses, citations
```

Environment of this run: macOS (Apple silicon), Python 3.12, PostgreSQL 16.16 + pgvector 1.0.0,
Tesseract 5.5.4, FastEmbed 0.10.0 (`BAAI/bge-small-en-v1.5`), deterministic extractive answer
provider (no external model). **Full suite: 341 passed, 0 failed, 0 skipped** (fixtures present).

## Results

| # | Check | Input | Expected | Observed | Result | Evidence (test / command) | Notes |
|---|---|---|---|---|---|---|---|
| 1 | Digital invoice extraction | `01_Juniper_Transit/01_steel_tax_invoice.pdf` (2 pages) | text layer, no OCR; 1-based pages in order; 30 line items over both pages; page subtotal kept separate from the invoice total | method `text_layer` on both pages; 30 line items; page subtotal 55,613.00 and total 112,406.80 as separate fields; seller Northforge Steelworks, GSTIN 05DEMOX0441J1ZX | PASS | `test_selectable_invoice_text_and_table`, `test_multi_page_invoice_keeps_page_order_and_links_the_table`, `test_A_steel_invoice_multi_page_items_and_totals` | |
| 2 | Scanned invoice OCR | `04_OCR_And_Recovery/03_scanned_invoice.png` | OCR with word confidence; rows with description, qty, unit price, amount | method `ocr`, min page confidence 93.1; 3 line items; 2 flagged regions | PASS | `test_png_scanned_invoice`, `test_png_and_jpeg_ocr` | |
| 3 | Handwriting / uncertainty | `01_Juniper_Transit/02_timber_handwritten_scan.pdf` | legible handwriting read where possible; unreadable ink flagged, never guessed; affected quantities stay null | 15 flagged regions over 2 pages; transcription shows `[illegible]` / `[?…]`; items with unreadable quantity have `quantity = null` | PASS | `test_scanned_timber_invoice_is_ocred_and_handwriting_is_flagged`, `test_B_timber_scan_reports_the_75_gap_and_keeps_handwriting_flagged`, `test_unreadable_marks_are_flagged_not_guessed` | Tesseract reads only part of the handwriting; the rest stays flagged (see limitations) |
| 4 | Rotated JPEG | `04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg` | orientation detected and corrected; same content as the upright scan; boxes match the served (rotated) image | `rotation_applied = 90`; 16 line items, same as the upright PNG; GSTIN kept as read and flagged `needs_review` | PASS | `test_rotated_jpeg_is_corrected_and_matches_the_upright_scan`, `test_rotated_jpeg_gstin_kept_as_read_and_flagged`, `test_rotated_photo_is_detected_and_corrected` (90/180/270) | |
| 5 | 173-row register | `02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf` (7 landscape pages) | every row kept with its headers across pages; not forced into the invoice schema | 173 rows in 7 tables; 12 columns; by section B2B 119 / CREDIT 21 / AMEND 20 / B2C 13; type `register` | PASS | `test_173_row_landscape_register`, `test_register_keeps_its_own_structure`, `test_long_landscape_register_keeps_every_row` | |
| 6 | Structured invoice extraction | steel invoice, credit note, PNG | vendor, invoice no., date, currency, line items (description, qty, unit price, amount), total; missing ≠ zero; credit-note values negative | NST-441 / 2026-12-02 / INR / total 112,406.80; credit note CN-RM-071: subtotal −1,782.00, tax −320.76, total −2,102.76, items −94.00, −187.00 …, original invoice RM-071; page-1-only timber PNG: `total = null`, `subtotal = null`, page subtotal 139,876.00 | PASS | `test_A_…`, `test_E_credit_note_negative_values_and_original_reference`, `test_H_page_one_only_has_page_subtotal_but_no_document_total`, `test_missing_is_null_and_zero_is_zero_in_the_database` | |
| 7 | Timber reconciliation mismatch | timber scan | report subtotal + tax vs printed total, do not correct | `TOTAL_MISMATCH`: calculated 273,802.48, displayed 273,877.48, **difference 75.00**, evidence page 2; printed total unchanged | PASS | `test_B_timber_scan_reports_the_75_gap_and_keeps_handwriting_flagged` | |
| 8 | PNG reconciliation mismatch | `03_scanned_invoice.png` | Σ rows vs printed total | rows 3,240.00 vs printed 3,250.00 → **difference 10.00** warning; total stays 3,250.00 | PASS | `test_G_png_rows_3240_vs_printed_3250` | |
| 9 | Long agreement, buried clause | Cedar: "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?" | operative clause from the middle of the 24-page agreement, not the generic deadline on page 1; notice represented accurately | answer cites `02_vendor_agreement_24_pages.pdf` **p.13, §13.2 Operative requirement**: "…within 14 calendar days after the scheduled delivery date" + "This specific rule overrides the standard shipment deadline in Section 01"; notice p.1 cited: "It does not change or state the filing deadline." | PASS | `test_cedar_buried_clause_outranks_decoys`, `test_cedar_notice_does_not_state_the_deadline`, `test_buried_clause_outranks_general_and_nearby_decoys`; `evaluation/official_questions.py` | context = one clause + its section path, not the agreement |
| 10 | Unsupported query → Not found | "What is the insurance policy number for shipment TC-7713?" (Cedar); "What is the bank account number of Northforge Steelworks?" (Juniper); "What is the capital of France?" (Meridian); "Who is the CEO of Northforge Steelworks?" (Juniper); "Who is the director of Rivetlane Metals Distribution?" (Meridian) | "Not found in the indexed documents." — no general-knowledge answer, no quoting of an unrelated fact | all five: `not_found`, "Not found in the indexed documents.", no citations | PASS | `test_unanswerable_questions` (5 cases), `test_unstated_detail_about_a_named_party_is_not_found`, `test_absent_information_is_not_found`, `test_manufacturer_gstin_alone_is_not_found`; `official_questions.py` | CEO/director cases fixed in this release; see limitations L1–L3 |
| 11 | Duplicate upload | same bytes uploaded twice into one client (also under a different filename) | existing document returned, no new document, job or search hit | second upload → 200, `duplicate: true`, same `document_id`; still one document and one job, so no second set of chunks and no duplicate search hit | PASS | `test_same_bytes_same_client_returns_existing_document_and_no_new_job`, `test_different_filename_identical_bytes_is_a_duplicate`, `test_duplicate_inside_one_batch` | |
| 12 | Same filename, different bytes | same filename, changed content | new document | new `document_id`, own job | PASS | `test_same_filename_different_bytes_is_a_new_document`; also `test_same_bytes_in_a_different_client_is_a_separate_document` | identity is (client, SHA-256) |
| 13 | Corrupted PDF | `04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf` | accepted, fails in the background at extraction with a clear error, not retried, others unaffected | upload 202; then `FAILED`, `failed_stage = EXTRACTION`, `error_code = UNREADABLE_FILE`, "PDF could not be opened…", `retryable: false`; the other 4 files of that folder READY | PASS | `test_corrupted_pdf_cannot_be_opened`, `test_damaged_pdf_is_accepted_then_fails_in_background_not_in_request`, `test_corrupt_file_fails_in_extraction_without_retry_and_without_blocking_others` | |
| 14 | Retry / recovery | simulated transient index failure (`index:transient:1`, and `:3`) | automatic retry with backoff succeeds; after 3 attempts → FAILED (INDEXING); manual retry resumes and succeeds; crashed worker's job reclaimed | as expected; reclaimed run counted as an attempt; stale worker cannot write after losing its lease; a job that keeps crashing workers ends FAILED | PASS | `test_transient_indexing_failure_recovers_automatically`, `test_retries_are_bounded_then_failed_then_manual_retry_resumes`, `test_job_of_a_crashed_worker_is_reclaimed_after_lease_expiry`, `test_a_job_that_keeps_crashing_workers_ends_failed`, `test_stale_worker_cannot_write_after_losing_its_lease`, `test_queued_jobs_survive_a_restart` | fault injection is off in production |
| 15 | READY-only search; old docs searchable while new ones process | doc A READY, doc B queued / processing / failed | only A is returned until B is published; B's chunks invisible even if they exist | as expected; B becomes searchable after publish; a failed indexing run leaves A searchable | PASS | `test_only_ready_documents_are_searchable`, `test_failed_indexing_keeps_older_documents_searchable`, `test_ready_means_indexed_and_searchable`, `test_document_is_not_ready_when_indexing_has_not_succeeded` | |
| 16 | Cross-firm isolation | Northstar users on Ledgerline client/document/page/image/export/query/citation URLs | 403, same as a non-existent id | 403 "Not found or access denied" on every route | PASS | `test_client_link_access_matrix`, `test_outsiders_are_denied_every_document_route`, `test_unassigned_and_other_firm_users_cannot_query`, `test_denials_are_indistinguishable_from_nonexistent_client` | |
| 17 | Same-firm unassigned denial | accountant `ravi` (assigned Meridian) on Juniper | 403; assigned accountant and owner allowed; client user only own client | as expected; assignment grants and revocation removes access immediately | PASS | `test_client_link_access_matrix`, `test_assignment_grants_and_revocation_removes_access_immediately`, `test_client_user_belongs_to_one_workspace` | |
| 18 | Cache MISS → HIT | same question twice (case / spacing / trailing `?` changed) | second is HIT with the same answer and citations | MISS then HIT, identical claims and citations; HIT ~2–3 ms vs fresh 34–948 ms | PASS | `test_repeat_question_is_a_hit_with_the_same_answer_and_citations`, `test_case_whitespace_and_trailing_punctuation_are_normalised`; `evaluation/cache_timings.py` | |
| 19 | Cache invalidation | new document becomes READY; other client; other firm; document filter; version change; TTL; size; BYPASS | MISS whenever the identity or index changes; no stale evidence | as expected; a "not found" answer becomes answered after a relevant document is published; FAILED documents do not invalidate | PASS | `test_new_ready_document_invalidates_and_no_stale_evidence_is_served`, `test_not_found_is_cached_until_a_relevant_document_is_published`, `test_same_question_in_another_client_does_not_hit`, `test_document_filter_is_part_of_the_identity`, `test_version_changes_bypass_earlier_entries`, `test_expired_entries_do_not_hit`, `test_size_bound_keeps_the_most_recently_used_entries`, `test_no_cache_recomputes_and_refreshes_the_entry` | |
| 20 | Citation authorization | citation `links.page_image` / `links.file` opened by an outsider; answer citing an id that was not retrieved | 403 for outsiders; unretrieved / unsupported claims rejected | 403 for other-firm and unassigned users, 401 without a session; invented ids and values absent from cited text rejected | PASS | `test_citation_links_open_only_for_authorized_users`, `test_claims_citing_unretrieved_evidence_are_rejected`, `test_values_absent_from_the_cited_evidence_are_rejected`, `test_a_cached_answer_is_not_served_without_access` | |
| 21 | Juniper official question | "Who supplied our steel stock, timber and safety shoes? What GSTIN is listed for the timber supplier?" | three suppliers, each cited from its own invoice; the timber supplier's GSTIN only, reported as read | Northforge Steelworks [steel invoice p.1], Cedarline Timber Company [timber scan p.1], Dockstep Industrial Footwear [footwear invoice p.1]; "GSTIN printed for supplier (seller) Cedarline Timber Company on invoice CT-205: OSDEMOX0205T1ZX (as read; it fails the GSTIN format check and needs review against the original)" | PASS | `test_juniper_official_two_part_question`, `test_two_sentence_party_question_answers_both_parts`; `official_questions.py` | Fixed in this release: the second sentence previously absorbed the first sentence's goods (see "Fixed during evaluation") |
| 22 | Meridian official question | "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?" | seller and manufacturer separate; manufacturer GSTIN only from the registration, cited separately; distributor GSTIN never assigned to the manufacturer | Seller Rivetlane Metals Distribution [invoice RM-071, credit note]; Manufacturer Arcbeam Rolling Works [same documents]; invoice prints no GSTIN for the manufacturer; GST registration record (separate citation) lists `OODEMOXO105A12X` as read, flagged needs review | PASS | `test_meridian_supplier_manufacturer_and_registration_are_kept_apart`, `test_party_question_names_the_manufacturer_without_borrowing_the_sellers_gstin`, `test_CD_seller_and_manufacturer_are_separate` | OCR read `0` as `O` on the scanned registration; it is flagged, not corrected |
| 23 | Conflict handling | two passages with different values and no precedence statement | `conflict` with both citations; a stated override is answered and the general rule explained | as expected | PASS | `test_different_values_without_precedence_are_a_conflict`, `test_specific_clause_with_precedence_answers_and_explains_the_general_rule`, `test_conflict_needs_two_surviving_claims` | synthetic passages; the fixtures contain an override (Cedar) rather than an unresolved conflict |
| 24 | Fairness | firm A with many queued jobs, firm B with one | B's job is not starved | B claimed before A's backlog drains | PASS | `test_busy_firm_does_not_starve_another_firm`, `test_concurrent_workers_never_process_the_same_job_twice` | |

## Fixed during evaluation

- **Juniper two-sentence question.** The question splitter replaced `?` with a space, so in
  "…timber and safety shoes? What GSTIN is listed for the timber supplier?" the goods *timber,
  safety shoes* were attached to the GSTIN sentence. The answer then had no supplier line for
  timber and added an unrequested GSTIN for the footwear seller. Fix: a question mark now ends a
  clause (`backend/app/retrieval/extractive.py`, `_clauses`). Regression tests added (one
  synthetic, one on the fixture). Not fixture-specific: no names or values were added to code.
- **Unstated detail about a named party.** "Who is the CEO of Northforge Steelworks?" returned
  the seller's quoted fact card as an answer. In passage mode the question word "CEO" occurs in
  no evidence and was simply dropped. Fix (`passage_answer`): when the question asks for no
  recognised value type, some content word is found in no evidence, and every remaining word is
  only a party name or role, the answer is "Not found in the indexed documents." (explanation
  names the missing detail). Party-mode questions are not affected. Regression tests:
  `test_unstated_detail_about_a_named_party_is_not_found`,
  `test_named_party_questions_that_the_evidence_covers_are_still_answered`, and two new fixture
  cases in `test_unanswerable_questions`.

## Limitations (what we would address next)

- **L1 — unstated detail asked about a party by role.** "Who is the CEO of the timber
  supplier?" is handled as a party question (it contains "supplier") and returns the supplier's
  quoted fact card instead of "not found". Nothing is invented (verbatim, cited), but it does not
  answer the question. Asked by name ("…of Cedarline Timber Company?") it is correctly not found.
  Next step: in party mode, treat a content word that no fact card or passage contains as an
  unanswered detail.
- **L2 — amount of a specific invoice.** "What is the total of invoice NST-441?" returns "not
  found" although the total (112,406.80) is extracted: the summary sentence that holds the amount
  does not repeat the invoice number, so it fails the passage coverage check. The value is
  visible in the document inspector and in `/structured`. Next step: answer amount/date questions
  that name a document number from that document's structured fields.
- **L3 — loosely worded questions** (e.g. "Where should incidents be reported?") can quote a
  weakly related sentence rather than "not found", because the extractive answerer has no
  attribute type to check for such questions.
- **Handwriting**: Tesseract reads some handwritten notes (e.g. "hold for review") and flags
  the rest; a fully handwritten page is marked `LOW_OCR_QUALITY` but individual misread words
  can still look "clear". The optional vision provider interface exists but no hosted
  provider is enabled (no paid API).
- **OCR character confusion** in free-text identifiers (invoice numbers, SKUs) cannot be
  detected because they have no format to validate (GSTINs are validated and flagged).
- **Demo hosting** (Render Free, 0.1 CPU): OCR of a scanned page can take minutes and the
  worker only runs while the service is awake (see `HLD/README.md` §6.1).

## Production smoke checks (manual, by the author, 2026-12-17)

Recorded by the author on the live Render + Neon deployment (not automated):
`GET /` and `/api/health` → 200; unauthenticated `GET /api/auth/me` → 401; login works;
upload of a digital PDF and of the scanned/handwritten Juniper document reached READY;
structured extraction, retrieval and citations shown; repeating a question showed cache
MISS → HIT.
