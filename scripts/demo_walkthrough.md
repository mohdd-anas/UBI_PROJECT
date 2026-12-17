# Reviewer walkthrough (about 10–15 minutes)

Works on the live demo or a local run. Demo password: provided privately with the submission.
The supplied fixtures are in the UBI fixtures ZIP (folders `01`–`04`).

**Before a live session on the free-tier demo:** open the site once a few minutes early (the
service sleeps when idle), and upload the fixtures you want to show ahead of time — at 0.1 CPU a
scanned page takes minutes to OCR. Keep one small digital PDF for the live upload in step 4.

| # | Do | What to point out |
|---|---|---|
| 1 | Sign in as **owner@ledgerline.demo** | Top bar: firm *Ledgerline Associates*, role *owner*, active client |
| 2 | Open the client switcher | Juniper Transit, Meridian Venue Works, Cedar Fulfilment — only this firm's clients |
| 3 | Select **Juniper Transit** → Documents | Status, pages, type of each document |
| 4 | Upload a file (e.g. `01_steel_tax_invoice.pdf` into a client that does not have it yet, or any new PDF) | The response is immediate (document id); the row moves `QUEUED → EXTRACTING → STRUCTURING → INDEXING → READY` |
| 5 | (while it processes) keep asking questions in the client | Questions keep working on READY documents — background processing does not block search |
| 6 | Open `01_steel_tax_invoice.pdf` | Text-layer extraction; 30 line items across 2 pages; seller / bill-to / ship-to / manufacturer shown separately; page subtotal vs total; *Download JSON export* |
| 7 | Open `02_timber_handwritten_scan.pdf` → *Pages & transcription* | OCR transcription with `[illegible]` / `[?…]`; flagged handwriting regions drawn on the page; nothing guessed |
| 8 | Same document → Reconciliation | *total mismatch, difference 75.00* — reported, not corrected; seller GSTIN shown **as read** with *needs review* |
| 9 | **Ask** (Juniper): *Who supplied our steel stock, timber and safety shoes? What GSTIN is listed for the timber supplier?* | Three suppliers, each cited from its own invoice; the timber GSTIN as read, flagged |
| 10 | Click a citation number | Evidence viewer: original page image, cited lines highlighted |
| 11 | Ask the same question again | Cache **HIT** (vs MISS the first time), same citations, a few ms |
| 12 | Switch to **Meridian Venue Works**; ask *Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?* | Answer differs from Juniper (different client, different documents). For the brief's "separate sessions": ask the steel question as **asha** (Juniper) in one browser and as **ravi** (Meridian) in a private window |
| 13 | Read the Meridian answer | Seller Rivetlane (distributor invoice), manufacturer Arcbeam, manufacturer GSTIN **only** from the separate registration scan (own citation); the distributor's GSTIN is never given to the manufacturer |
| 14 | Switch to **Cedar Fulfilment**; ask *What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?* | 14 calendar days from the agreement **p.13, §13.2**, with its override of the general Section 01 deadline; the notice "does not change or state the filing deadline" |
| 15 | Click the p.13 citation; open *retrieval trace* | The buried clause on page 13 of 24 ranks first, above the page-1 general deadline |
| 16 | Ask *What is the insurance policy number for shipment TC-7713?* | **Not found in the indexed documents.** |
| 17 | Upload a file that is already in the client | *duplicate — same bytes…*, existing document, no second search hit |
| 18 | Sign in as **omar@northstar.demo** (OCR and Recovery Lab); upload `corrupted_invoice_expected_failure.pdf` | Accepted, then *FAILED · EXTRACTION · UNREADABLE_FILE*, not retryable; other documents unaffected |
| 19 | (same) the PNG / rotated JPEG in that client | READY; rotated JPEG corrected; PNG reconciliation *difference 10.00* |
| 20 | Sign in as **ravi@ledgerline.demo** (assigned only to Meridian) | Switcher shows only Meridian |
| 21 | Paste a Juniper document or citation URL (e.g. `…/api/clients/<Juniper id>/documents/<doc id>/pages/1/image`) | **403 Not found or access denied** — unassigned member of the same firm |
| 22 | Sign in as **owner@northstar.demo** | Only Northstar's client; no Ledgerline data anywhere |
| 23 | Paste the same Ledgerline URL | **403** — member of another firm (no session → 401) |

Retry after a simulated transient failure is shown by the automated tests (fault injection is
disabled on the public demo): `tests/test_jobs.py::test_transient_indexing_failure_recovers_automatically`
and `::test_retries_are_bounded_then_failed_then_manual_retry_resumes`.

## Scripted local run

`scripts/demo_walkthrough.sh` recreates only the database `practicedesk_demo`, seeds it with a
random password (never printed), builds the UI, starts the API (:8010) and the worker, and drives
Google Chrome through 18 asserted steps (`frontend/e2e/walkthrough.mjs`). It writes
`evaluation/output/walkthrough/walkthrough-report.md` and screenshots (git-ignored).

```bash
docker compose up -d db
(cd frontend && npm ci)
./scripts/demo_walkthrough.sh            # HEADED=1 to watch the browser
```

Needs Docker, `uv`, Node 20, Google Chrome and the fixtures in `./UBI_SDE_Dense_Demo_Fixtures`
(or `FIXTURES_DIR`).
