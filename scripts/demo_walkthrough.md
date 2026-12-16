# Reviewer walkthrough

Two ways to see the prototype end to end: the scripted run (automated, about 3 minutes)
and the same steps by hand.

## 1. Scripted run

Prerequisites: Docker (for Postgres), `uv`, Node 20, Google Chrome, and the supplied fixtures
in `./UBI_SDE_Dense_Demo_Fixtures` (or set `FIXTURES_DIR`). The fixtures are not in the repository.

```bash
docker compose up -d db
(cd frontend && npm ci)
./scripts/demo_walkthrough.sh            # HEADED=1 to watch the browser
```

The script:
1. recreates **only** the database `practicedesk_demo`, migrates it and seeds the two demo
   firms (a random demo password is generated unless `DEMO_PASSWORD` is set; it is never printed);
2. builds the UI and starts the real API (port 8010) and the background worker;
3. runs `frontend/e2e/walkthrough.mjs`, which drives Chrome through the steps below and asserts
   each outcome;
4. writes `evaluation/output/walkthrough/walkthrough-report.md` and numbered screenshots
   (git-ignored), then stops the servers.

The answerer is the deterministic extractive one (no external model, no API key).

## 2. Steps (what the script does, and what to do by hand)

Demo accounts (password = `DEMO_PASSWORD` used when seeding):

| Email | Firm | Role | Clients |
|---|---|---|---|
| asha@ledgerline.demo | Ledgerline Associates | accountant | Juniper Transit, Cedar Fulfilment |
| ravi@ledgerline.demo | Ledgerline Associates | accountant | Meridian Venue Works |
| owner@ledgerline.demo | Ledgerline Associates | owner | all Ledgerline clients |
| omar@northstar.demo | Northstar Tax & Advisory | accountant | OCR and Recovery Lab |

| # | Do | Expect |
|---|---|---|
| 1 | Sign in as **asha** | Top bar shows *Firm Ledgerline Associates (accountant) · Client …* |
| 2 | Open the client switcher | Only *Cedar Fulfilment* and *Juniper Transit* (not Meridian) |
| 3 | Select Juniper; upload the three `01_Juniper_Transit` files at once | Each shows QUEUED → EXTRACTING / STRUCTURING / INDEXING → READY, live |
| 4 | Upload `01_steel_tax_invoice.pdf` again | *duplicate — same bytes …; not processed again* |
| 5 | Open `01_steel_tax_invoice.pdf` | Structured data: 30 line items across 2 pages, seller, separate parties, totals; *Download JSON export* |
| 6 | Open `02_timber_handwritten_scan.pdf` | Reconciliation *total: mismatch, difference 75.00*; seller GSTIN shown as read with *needs review* (not corrected) |
| 7 | Click a *p.1* link next to a value | Evidence viewer: original page image with the source region highlighted |
| 8 | *Pages & transcription* → page 2 | Transcription with `[illegible]`; flagged handwriting regions drawn on the page |
| 9 | *Ask*: "Who supplied our steel stock, timber and safety shoes?" | Answered; three suppliers, each with its own numbered citation; *cache MISS* |
| 10 | Click a citation number / *View evidence* | Page image loaded through the authorized endpoint; cited lines highlighted |
| 11 | Ask the same question again (any case/punctuation) | *cache HIT*, a few ms |
| 12 | Tick *bypass cache* and ask | *cache BYPASS* (recomputed; entry refreshed) |
| 13 | "What is the bank account number of Northforge Steelworks?" | *Not found in the indexed documents.* |
| 14 | Scope = *Only: 02_timber_handwritten_scan.pdf*; "What GSTIN is listed for the timber supplier?" | Citations only from that document |
| 15 | Switch to Cedar | No Juniper documents or answers remain on screen |
| 16 | Upload the three `03_Cedar_Fulfilment` files; ask "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?" | 14 calendar days from the agreement p.13 §13.2 (with its override sentence) and the notice's own "does not change or state the filing deadline"; open the trace to see the ranking |
| 17 | Sign in as **omar**; upload `corrupted_invoice_expected_failure.pdf` and `timber_invoice_handwritten_rotated.jpg` | Corrupted PDF: *FAILED · EXTRACTION*, not retryable; rotated JPEG: READY |
| 18 | Sign in as **ravi**; paste a Juniper URL (`#/firm/…/client/<Juniper id>`) | The UI stays on Meridian; opening a Juniper citation image URL returns *403 Not found or access denied* (other firm also 403, no session 401) |

## Notes

- Expected values in the walkthrough are assertions about the supplied fixtures; the
  application contains no fixture names, numbers or answers (`grep` check in the Phase 7 report).
- A transient-failure retry is shown by the automated tests (fault injection is disabled on
  normal servers): `tests/test_jobs.py`.
