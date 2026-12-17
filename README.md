# Practice Desk

Document intelligence for accounting practices: a multi-tenant web app where firms upload
client paperwork (PDF, PNG, JPEG), get page-by-page transcriptions and structured invoice data
with source evidence, and ask plain-language questions that are answered **only** from the
client's own processed documents, with citations to the exact page and passage.

Built for the UBI SDE take-home assignment (*Practice Desk: Document Intelligence for
Accountants*).

- **Live demo:** https://ubi-project.onrender.com — demo credentials (including the demo password) are provided privately with the submission.
  - Hosted on **Render Free**: the service sleeps after about 15 minutes without traffic, so the
    first request after a pause can take a few minutes while it cold-starts.
  - The demo instance has 0.1 CPU: **OCR of a scanned page can take several minutes**; digital
    PDFs are much faster. Status updates live while a document processes.
  - The demo does **not** need a paid LLM API: answers come from the built-in deterministic,
    evidence-quoting answerer.
- **Design:** [`HLD/`](HLD/README.md) (architecture, production scale) ·
  [`LLD/`](LLD/README.md) (data model, API contracts, jobs, retrieval, citations, cache)
- **Evaluation:** [`evaluation/results.md`](evaluation/results.md) ·
  **Requirements matrix:** [`docs/REQUIREMENTS_CHECKLIST.md`](docs/REQUIREMENTS_CHECKLIST.md) ·
  **Reviewer walkthrough:** [`scripts/demo_walkthrough.md`](scripts/demo_walkthrough.md)

## Features

| Area | What works |
|---|---|
| Tenancy | firms are tenants; owner/admin/accountant/client-user roles; client workspaces with assignments; signup creates a new one-person practice; invites to join a firm; every boundary enforced on the server and in the database (composite foreign keys) |
| Upload | batches of PDF/PNG/JPEG (type from bytes), documented limits, immediate `202` with a stable document/job id, SHA-256 deduplication per client |
| Background processing | durable PostgreSQL job queue, leases, bounded retries with backoff, crash recovery, per-firm fairness; status `QUEUED → PROCESSING (EXTRACTING → STRUCTURING → INDEXING) → READY / FAILED` with the failing stage |
| Extraction | text layer for digital pages, Tesseract OCR for scans and images (orientation correction), mixed pages, tables with headers across pages, reading order, 1-based pages, word boxes and confidence; unreadable or uncertain regions flagged, never guessed |
| Structured data | document type, invoice number/date/currency, separate seller / bill-to / ship-to / manufacturer / GST registrant, line items, totals, GSTIN format checks, Decimal reconciliation warnings; missing values are `null`, never `0`; credit notes stay negative; JSON export |
| Search and answers | hybrid retrieval (full-text + pgvector + exact identifiers, RRF) over **READY documents of the selected client only**; clause-level evidence; answers with numbered citations (document, page, section, quote, highlight box); "Not found in the indexed documents." when unsupported; conflicts shown |
| Reuse | tenant-scoped query cache with visible HIT / MISS / BYPASS, invalidated when a new document becomes READY |
| UI | sign-in, firm and client always visible, client switcher, upload with live status, document inspector (fields, parties, line items, warnings, transcription, flagged regions), ask, evidence viewer on the original page image |

## Architecture summary

```
Browser (React SPA) ──HTTPS──> FastAPI API ──> PostgreSQL + pgvector (all state)
                                   ▲                  ▲
                                   │                  │ claim jobs (SKIP LOCKED, leases)
                         same Docker image ──> background worker ──> PyMuPDF / Tesseract / FastEmbed
```

One Docker image runs migrations, the worker and the API (`backend/start.sh`). All durable
state — uploaded bytes, pages, structured data, chunks and embeddings, jobs, history, cache —
is in PostgreSQL, so the container is stateless. Details and diagrams: [`HLD/README.md`](HLD/README.md).

## Tech stack

| Layer | Technology |
|---|---|
| API / worker | Python 3.12, FastAPI, SQLAlchemy Core 2.1, psycopg 3, Alembic, Pydantic settings |
| Database | PostgreSQL 16 + pgvector (Neon in the demo deployment) |
| Extraction | PyMuPDF (text layer, rendering, tables), Tesseract 5 via pytesseract (OCR, orientation), Pillow |
| Embeddings | FastEmbed (ONNX Runtime) with `BAAI/bge-small-en-v1.5`, 384 dimensions, CPU |
| Auth | argon2 password hashes, opaque session tokens (SHA-256 stored), HttpOnly cookies, CSRF header |
| Frontend | React 18 + TypeScript, Vite |
| Packaging | uv (Python), npm (frontend), Docker |

## Repository structure

```
backend/
  app/                 FastAPI app: routes/, authz.py, documents/ (ingest), jobs/ (queue, runner, stages),
                       extraction/, structuring/, indexing/, retrieval/, llm/, worker.py, seed.py, config.py
  migrations/          Alembic migrations 0001–0007
  start.sh             container entrypoint: migrate → worker (restart loop) → uvicorn
frontend/              React SPA (src/), scripted browser walkthrough (e2e/walkthrough.mjs)
tests/                 pytest suite (API, jobs, extraction, structuring, retrieval, cache, tenancy, fixtures)
evaluation/            results.md, fixture loader, official questions, timing scripts
HLD/  LLD/             high-level and low-level design
docs/                  requirements checklist, deployment notes
scripts/               reviewer walkthrough (guide + script)
Dockerfile  docker-compose.yml  .env.example
```

## Local setup

### Prerequisites

- Docker (for PostgreSQL + pgvector)
- [uv](https://docs.astral.sh/uv/) (installs Python 3.12 and the backend dependencies)
- Tesseract OCR 5 with English and OSD data (`brew install tesseract` / `apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-osd`)
- Node.js 20 + npm (frontend)

### 1. Configure

```bash
cp .env.example backend/.env        # local defaults work as-is; never commit .env
```

Environment variables (all optional locally; see `.env.example` and `backend/app/config.py`):

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | local compose DB on port 5433 | PostgreSQL URL (`postgresql://…` or `postgresql+psycopg://…`; add `?sslmode=require` for hosted databases) |
| `APP_ENV` | `development` | `production` forces Secure session cookies |
| `COOKIE_SECURE` | `false` | Secure cookies outside production (HTTPS) |
| `WORKER_CONCURRENCY` | `2` | job threads per worker process |
| `PER_FIRM_MAX_RUNNING` | `1` | fairness cap: running jobs per firm |
| `LLM_PROVIDER` | `fake` | deterministic answerer; `anthropic` enables the optional external model (needs `ANTHROPIC_API_KEY`, `LLM_MODEL_ANSWER`) |
| `EMBED_MODEL` | `BAAI/bge-small-en-v1.5` | local embedding model (baked into the Docker image) |
| `QUERY_CACHE_ENABLED`, `QUERY_CACHE_TTL_SECONDS`, `QUERY_CACHE_MAX_PER_CLIENT` | `true`, `86400`, `500` | query cache |
| `RETRIEVAL_VERSION`, `ANSWER_VERSION` | see `.env.example` | part of the cache key; bump when logic changes |
| `DEMO_PASSWORD` | — | only for `python -m app.seed` |
| `MAX_UPLOAD_BYTES`, `MAX_FILES_PER_UPLOAD`, `MAX_PDFS_PER_CLIENT`, `MAX_DOCUMENTS_PER_CLIENT`, `MAX_PDF_PAGES` | 20 MB, 20, 50, 200, 100 | input limits |

### 2. Database, migrations, demo data

```bash
docker compose up -d db                       # PostgreSQL 16 + pgvector on localhost:5433
cd backend
uv sync                                       # Python dependencies
uv run alembic upgrade head                   # create the schema
DEMO_PASSWORD='choose-a-password' uv run python -m app.seed   # two demo firms, clients and users
```

The seed is idempotent (re-running changes nothing; it never resets passwords). It creates:

| Firm | Clients | Users (all share `DEMO_PASSWORD`) |
|---|---|---|
| Ledgerline Associates | Juniper Transit, Meridian Venue Works, Cedar Fulfilment | `owner@ledgerline.demo` (owner), `asha@ledgerline.demo` (Juniper, Cedar), `ravi@ledgerline.demo` (Meridian), `accounts@juniper.demo` (client user, Juniper) |
| Northstar Tax & Advisory | OCR and Recovery Lab | `owner@northstar.demo` (owner), `omar@northstar.demo` (OCR and Recovery Lab) |

### 3. Run the API, the worker and the UI

```bash
# terminal 1 — API on :8000
cd backend && uv run uvicorn app.main:app --reload
# terminal 2 — background worker (processes uploads)
cd backend && uv run python -m app.worker
# terminal 3 — UI on :5173 (proxies /api to :8000)
cd frontend && npm ci && npm run dev
```

Or run the production image locally (migrations + worker + API + built UI on :8000):

```bash
docker compose --profile app up --build
```

**Worker behaviour:** uploads return immediately; the worker claims jobs from PostgreSQL,
processes them stage by stage and publishes READY. If the worker stops, queued jobs wait and
an interrupted job is picked up again after its lease (300 s) expires; after 3 failed attempts a
document is FAILED with the failing stage.

### 4. Fixtures

The supplied UBI demo fixtures are **not committed** (redistribution not confirmed). Unzip
them to `./UBI_SDE_Dense_Demo_Fixtures/` (or set `FIXTURES_DIR`). To load them into the seeded
dev database with the real processing code:

```bash
cd backend && uv run python ../evaluation/load_fixtures.py     # --reset to reload
```

Each folder maps to its client (01 Juniper Transit, 02 Meridian Venue Works, 03 Cedar
Fulfilment, 04 OCR and Recovery Lab). Any other PDF/PNG/JPEG can be uploaded through the UI or
API — nothing in the code is specific to these files.

## Tests and evaluation

```bash
docker compose up -d db
cd backend && uv run pytest -q                 # 341 tests; uses its own database practicedesk_test
cd frontend && npm run build                   # typecheck (tsc -b) + production build
```

Tests run against a real PostgreSQL in a dedicated `*_test` database (they refuse any other).
Tests that use the supplied fixtures (in `tests/test_fixture_*.py`) skip when the fixtures are
absent. The scripted end-to-end UI walkthrough (Chrome) is `scripts/demo_walkthrough.sh`.

Evaluation (inputs, expected vs observed, pass/fail, commands): [`evaluation/results.md`](evaluation/results.md).
Official questions on the loaded fixtures: `cd backend && uv run python ../evaluation/official_questions.py`.

## Using the application

1. Sign in (e.g. `owner@ledgerline.demo`). The top bar always shows the **active firm, your
   role and the active client**; the switcher lists only clients you may open.
2. **Documents**: drop or pick files; each shows `QUEUED → EXTRACTING → STRUCTURING → INDEXING
   → READY` (or `FAILED` with the stage, error and a retry button when retryable). A duplicate
   upload says so and points at the existing document.
3. **Inspect** a document: type, fields, separate parties, line items, totals, reconciliation
   warnings, needs-review badges, page transcription, flagged regions; every value links to its
   source region on the page image; *Download JSON export*.
4. **Ask**: across all READY documents or one document. Answers show numbered citations; click
   one to open the original page with the passage highlighted. The cache status (MISS / HIT /
   BYPASS) and the retrieval trace are shown.

A shorter reviewer script (about 10 minutes) is in [`scripts/demo_walkthrough.md`](scripts/demo_walkthrough.md).

## API

FastAPI serves OpenAPI at `/docs`. The contracts — including the query response with
citations, the upload response, the document status payload, the structured-data JSON
(`practicedesk.structured/1`) and the extraction export (`practicedesk.extraction_export/1`) —
are documented in [`LLD/api.md`](LLD/api.md).

## Deployment

Demo deployment: one **Render Free** web service built from this `Dockerfile` (branch `main`)
and a **Neon Free** PostgreSQL database with pgvector. Configuration is environment variables
only: `DATABASE_URL` (Neon **direct** connection, `sslmode=require`), `APP_ENV=production`,
`WORKER_CONCURRENCY=1`; health check `/api/health`; migrations run at container start. Steps and
notes: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

Free-tier behaviour a reviewer may notice: the service sleeps after ~15 minutes idle and the
first request then waits for a cold start; the instance has 0.1 CPU, so OCR of a scanned page
can take minutes; the worker runs in the same container and only while it is awake (queued
jobs are durable and continue). The recommended production topology — separately scaled API,
OCR and indexing workers, object storage, read replicas — is in
[`HLD/production-scale.md`](HLD/production-scale.md).

## Known limitations

- The default answerer is deterministic and extractive: it quotes evidence and handles party
  questions (supplier / manufacturer / GSTIN) and single-value passage questions (deadlines,
  dates, amounts, identifiers); it does not write fluent prose. Known gaps (evaluation L1–L3):
  a detail nobody states, asked about a party *by role* ("Who is the CEO of the timber
  supplier?"), returns the supplier's quoted fact instead of "not found" (asked about a party by
  **name** it is correctly "not found"); "What is the total of invoice NST-441?" is "not found"
  although the total is extracted (it is shown in the document inspector and the JSON export);
  loosely worded questions can quote a weakly related sentence.
- Handwriting: Tesseract reads part of it; the rest is flagged for review. No hosted vision
  model is enabled (the interface exists).
- OCR confusions in free-text identifiers (invoice numbers, SKUs) cannot be detected; GSTINs
  are format-checked and flagged, never corrected.
- Firm administration (signup, creating clients, invites, assignments) is available through
  the API (tested) but has no screens in the UI; the demo uses seeded firms.
- No document deletion route; no login rate limiting; original files are stored in
  PostgreSQL (object storage is the production plan).
- Demo hosting limits as described under Deployment.

## Security notes

- No credentials in the repository; `.env` is git-ignored; `.env.example` has local defaults only.
  The demo password is shared privately with the submission.
- Sessions: random tokens, only SHA-256 stored; cookies HttpOnly, SameSite=Lax, Secure in
  production; CSRF header required on state-changing calls; same-origin only (no CORS).
- Every tenant route resolves the firm from the database and checks client access; unknown and
  forbidden ids return the same 403. Search, cache and citation links are tenant-scoped inside
  SQL; authorization runs before the cache.
- Uploaded content is treated as data: types from magic bytes, filenames never used as paths,
  size/page/pixel limits, processing in the background worker.
- The optional external model receives only retrieved evidence, and every answer passes the
  same server-side grounding validator.

## External tools and APIs

- **Runtime (all free, self-hosted):** PostgreSQL + pgvector, Tesseract OCR, PyMuPDF,
  FastEmbed / ONNX Runtime with the `BAAI/bge-small-en-v1.5` model (downloaded once at
  image build), FastAPI, React. **No paid API is required or used by default.**
- **Optional:** Anthropic API as an alternative answer provider (`LLM_PROVIDER=anthropic`);
  disabled in the demo deployment and in tests.
- **Hosting:** Render (web service), Neon (PostgreSQL).
- **Development assistance:** an AI coding assistant (Claude Code) was used while building
  and documenting this project.
