# Practice Desk — High-Level Design

This folder describes **what is built** (the current prototype) and **what we would run in
production** for thousands of accountants. The two are kept apart on purpose: every
"current" statement below is backed by code in this repository; everything under
"Recommended production architecture" is a plan, not something that exists today.

| Document | Contents |
|---|---|
| this file | system overview, diagrams, request/data flows, tenant boundaries, storage, deployment |
| [production-scale.md](production-scale.md) | traffic assumptions, capacity plan, what scales separately, fairness, backlog and latency signals, dependency failures, storage/indexing/cost trade-offs |

Low-level details (schema, API contracts, state machine, retry rules, citation mapping,
cache key) are in [`../LLD/`](../LLD/README.md).

---

## 1. Current prototype at a glance

One Docker image contains three things, started by `backend/start.sh`:

1. `alembic upgrade head` (schema migrations, idempotent)
2. the **background worker** (`python -m app.worker`, restarted by a shell loop if it exits)
3. the **API + built UI** (`uvicorn app.main:app`, FastAPI serving the React single-page app)

All durable state (users, firms, uploaded bytes, page transcriptions, structured data, chunks
+ embeddings, jobs, query history, query cache) lives in **one PostgreSQL database with the
pgvector extension**. The container itself is stateless: it can be killed at any moment and a
new one carries on from the database.

| Concern | Current choice | Why |
|---|---|---|
| API | FastAPI (Python 3.12), sync SQLAlchemy Core, psycopg 3 | one language for API, worker, OCR and retrieval |
| UI | React + TypeScript (Vite), no UI framework, served by the API (same origin) | no CORS, cookie auth stays simple |
| Job queue | PostgreSQL table `jobs`, `SELECT … FOR UPDATE SKIP LOCKED`, leases | no extra infrastructure; jobs survive restarts |
| File storage | PostgreSQL `document_blobs` (bytea) | single durable store for the prototype (see production for object storage) |
| Text extraction | PyMuPDF text layer for digital pages; Tesseract OCR for scanned pages/regions | free, local, word boxes + confidence |
| Structuring | deterministic Python (labels, header synonyms, Decimal arithmetic) | traceable, no paid model needed |
| Embeddings | FastEmbed ONNX `BAAI/bge-small-en-v1.5` (384 dims), baked into the image | local, no API key, CPU-only |
| Search | PostgreSQL full-text + pgvector cosine + exact-identifier match, fused with RRF | one database, tenant filter inside every query |
| Answering | deterministic extractive answerer + server-side grounding validator; optional external LLM behind an interface (off by default) | no paid API; nothing is invented |
| Reuse | PostgreSQL `query_cache` table keyed on tenant + index version + versions | tenant-scoped, inspectable, invalidated by index changes |

### 1.1 System diagram (with firm and client boundaries)

```mermaid
flowchart LR
  subgraph Browser["Reviewer / accountant browser"]
    UI["React SPA<br/>(firm + client always shown)"]
  end

  subgraph Container["Docker container (one Render web service)"]
    API["FastAPI API<br/>session cookie + CSRF header<br/>authz: get_client_context()"]
    W["Background worker<br/>WORKER_CONCURRENCY job threads<br/>+ heartbeat"]
    EMB["FastEmbed ONNX<br/>(local embedding model)"]
    TES["Tesseract OCR<br/>PyMuPDF"]
  end

  subgraph PG["PostgreSQL + pgvector (Neon)"]
    direction TB
    subgraph FirmA["Firm A (tenant)"]
      subgraph ClientA1["Client workspace A1"]
        D1["documents, document_blobs<br/>pages, structured data<br/>chunks + embeddings<br/>queries, query_cache"]
      end
      subgraph ClientA2["Client workspace A2"]
        D2["…same tables, other client_id…"]
      end
    end
    subgraph FirmB["Firm B (tenant)"]
      D3["…same tables, other firm_id…"]
    end
    Q["jobs (queue)<br/>firm_id, client_id, lease"]
    AUTH["users, firm_memberships,<br/>client_assignments, sessions"]
  end

  UI -- "HTTPS, same origin" --> API
  API -- "upload: hash, dedupe, store, enqueue" --> Q
  API -- "read only READY + scoped" --> D1
  API --> AUTH
  W -- "claim (SKIP LOCKED, per-firm cap)" --> Q
  W --> TES
  W --> EMB
  API --> EMB
  W -- "write pages / structure / chunks,<br/>publish READY" --> D1
```

Every tenant-owned row carries `firm_id` **and** `client_id`; child tables reference
`documents (firm_id, client_id, id)` with composite foreign keys, so a row can never point at a
document of another client even if application code had a bug.

## 2. Request and data flows

### 2.1 Upload → queue → extraction → structuring → indexing → publish

```mermaid
flowchart TB
  U["POST /api/clients/{client}/documents<br/>(multipart, 1..20 files)"] --> A{"authorized for client?<br/>(before reading the body)"}
  A -- no --> X403["403 Not found or access denied"]
  A -- yes --> V["per file: size limit, type from magic bytes,<br/>SHA-256 of the bytes"]
  V -- "unsupported / too large" --> R["rejected (per-file result)"]
  V --> DUP{"(client_id, sha256)<br/>already exists?"}
  DUP -- yes --> E["return existing document id<br/>duplicate: true — no new job"]
  DUP -- no --> S["one transaction: documents row (QUEUED)<br/>+ document_blobs + jobs row"]
  S --> ACK["202 Accepted with stable document_id + job_id<br/>(no extraction has run)"]
  S -.-> WQ["worker claims job<br/>status PROCESSING"]
  WQ --> ST1["inspect + extract (EXTRACTING)<br/>text layer or OCR per page/region"]
  ST1 --> ST2["structure (STRUCTURING)<br/>type, fields, parties, line items, reconciliation"]
  ST2 --> ST3["index (INDEXING)<br/>chunks + embeddings + tsvector"]
  ST3 --> PUB["publish in one transaction:<br/>document READY + job succeeded<br/>+ client index_version + 1"]
  ST1 & ST2 & ST3 -- "transient error" --> RQ["re-queue with backoff<br/>(max 3 attempts)"]
  ST1 & ST2 & ST3 -- "permanent error / attempts used" --> F["FAILED<br/>failed_stage = EXTRACTION | INDEXING"]
```

Key properties (all covered by automated tests, see `../evaluation/results.md`):

- The upload response is returned **before** any extraction runs (stable `document_id`).
- Each stage writes its output and its checkpoint in one transaction while proving it still
  owns the job lease, so a retry resumes from the first incomplete stage and re-running a stage
  replaces its output instead of duplicating it.
- **READY is set only by the publish step**, after chunks and embeddings are committed, in the
  same transaction that bumps the client's `index_version`. Retrieval filters on
  `documents.status = 'READY'`, so a half-indexed document is never served and other READY
  documents stay searchable while new ones process.

### 2.2 Query → retrieval → grounded answer → citations

```mermaid
flowchart TB
  Q["POST /api/clients/{client}/query<br/>{question, document_id?, no_cache?}"] --> AZ{"session + client access<br/>(+ document belongs to client and is READY)"}
  AZ -- no --> D["401 / 403"]
  AZ -- yes --> CK{"query_cache HIT?<br/>key = firm, client, index_version,<br/>question, filter, versions"}
  CK -- "HIT (every cited doc still READY)" --> OUT["answer + citations<br/>cache.status = HIT"]
  CK -- MISS / BYPASS --> H["hybrid retrieval inside SQL scope:<br/>firm_id AND client_id AND status = READY<br/>[AND document_id]<br/>full-text + vector + exact id → RRF"]
  H --> EV["top evidence E1..E8<br/>(+ party fact cards for party questions)"]
  EV --> P["answer provider<br/>(deterministic extractive by default)"]
  P --> G["grounding validator: cited ids must be retrieved evidence;<br/>numbers/ids in a claim must appear in the cited text"]
  G -- "no claim survives" --> NF["Not found in the indexed documents."]
  G --> C["citations: document, 1-based page, section path,<br/>quote, line ids, bbox, authorized links"]
  C --> ST["store in user's history + query_cache"]
  ST --> OUT2["answer + citations<br/>cache.status = MISS / BYPASS"]
```

The whole agreement is never sent as context: retrieval returns at most 8 evidence items
(clause-level chunks of ≤ 1,400 characters, each with its section path as context).

## 3. Multi-tenant boundaries

| Boundary | Where it is enforced |
|---|---|
| Firm (tenant) | `get_firm_context` / `get_client_context` FastAPI dependencies resolve the firm **from the database row**, never from request input; non-members get the same 403 as for a non-existent id |
| Client workspace | owners/admins see every client of their firm; accountants only assigned clients (`client_assignments`); a client user belongs to exactly one client |
| Data at rest | `firm_id` + `client_id` on every tenant row; composite foreign keys to `clients (firm_id, id)` and `documents (firm_id, client_id, id)` |
| Search | tenant + READY filter inside every retrieval SQL statement; no unscoped search function exists |
| Cache | rows carry `firm_id` + `client_id`; lookup checks those columns, not only the hash; authorization runs before lookup |
| Citations / evidence | page, page-image, file and export routes are under `/api/clients/{client}/documents/{doc}` and require the same client access |
| Chat context | no conversation memory is sent to the answerer; a follow-up must reference the caller's own query in the same client |
| Sessions | opaque random token in an HttpOnly, SameSite=Lax cookie (Secure in production); only its SHA-256 is stored; state-changing calls also need a custom CSRF header |

Signing up creates a **new** one-person firm; joining an existing firm is only possible with an
invite created by that firm's owner/admin.

## 4. Storage

| Data | Table(s) | Notes |
|---|---|---|
| Uploaded bytes | `document_blobs` | bytea; deduplicated per client by SHA-256 |
| Page transcription + layout (lines, words, boxes, confidence, flags) | `document_pages` | 1-based `page_no`; JSONB layout |
| Structured result | `document_structures`, `extracted_fields`, `line_items`, `extraction_warnings` | NUMERIC money, NULL ≠ 0, evidence per field |
| Search index | `chunks` | `tsvector` (GIN) + `vector(384)` + section path, page, line ids, bbox |
| Jobs and audit | `jobs`, `document_events`, `upload_events`, `worker_heartbeats` | job state survives restarts |
| Questions | `queries` (per-user history), `query_cache` (per-client reuse) | |

## 5. OCR / extraction strategy (clean text vs dense tables vs difficult images)

One pipeline, with the expensive step invoked only where needed:

- **Digital page** (enough selectable text): PyMuPDF text layer with word boxes, reading
  order rebuilt from geometry; ruled/aligned tables detected with PyMuPDF and kept as rows with
  their headers (continuation across pages, summary rows typed separately). No OCR.
- **Scanned page / PNG / JPEG**: rendered at 300 DPI (small scans upscaled), orientation detected
  (Tesseract OSD with a trial-OCR fallback), then Tesseract OCR with word confidences. Lines
  are classified clear / uncertain / illegible; unread ink and low-confidence regions are
  **flagged for review, never guessed**.
- **Mixed page**: keeps the text layer and OCRs only image regions without selectable text.
- **External step**: an optional vision/LLM provider interface exists but is **off by default**;
  without it, flagged regions stay flagged and the document is still READY with a
  `VISION_UNAVAILABLE` warning. A provider error never fails a document.

## 6. Deployment

### 6.1 Current demo deployment (observed live)

| Component | Service |
|---|---|
| API + worker + UI | one **Render Free** web service running this repository's `Dockerfile` (branch `main`) |
| Database | **Neon Free** PostgreSQL with pgvector, direct (non-pooled) connection, `sslmode=require` |
| Config | environment variables only (`DATABASE_URL`, `APP_ENV=production`, `WORKER_CONCURRENCY=1`); no secrets in the repository |
| Migrations | `alembic upgrade head` at container start (`backend/start.sh`), logged with timestamps |
| Health check | `GET /api/health` (no dependencies) |

Free-tier characteristics a reviewer will notice (these are properties of the demo hosting,
not of the design):

- Render Free **sleeps after ~15 minutes without traffic**; the first request after that waits
  for a cold start (container start, migrations check, model-free API import). At 0.1 CPU this
  can take a few minutes.
- The instance has **0.1 CPU and 512 MB RAM**. OCR of one scanned page can take minutes
  (measured locally under the same CPU limit: ~158 s per 300-DPI page vs ~5 s at 1 CPU), and
  indexing embeds chunks on the same CPU.
- The worker runs **inside the same container**, so it only processes jobs while the service is
  awake. Queued jobs are durable in PostgreSQL and continue on the next wake-up.
- Neon Free autosuspends the database when idle; the first query after that adds a short
  resume delay (handled by `pool_pre_ping`).

### 6.2 Recommended production topology

```mermaid
flowchart LR
  LB["Load balancer / CDN<br/>(static SPA)"] --> API1["API pods (N)<br/>stateless, autoscaled on CPU/latency"]
  API1 --> PGP["PgBouncer (session mode)"]
  PGP --> PGM[("PostgreSQL primary<br/>+ pgvector")]
  PGM --> PGR[("read replicas<br/>(search, history)")]
  API1 --> OBJ[("Object storage<br/>original files, page images")]
  API1 --> RC["(optional) shared cache"]
  subgraph Workers["Worker pools — scaled on queue depth and age"]
    WX["extract/OCR workers<br/>(CPU-heavy, per-firm caps)"]
    WI["index/embedding workers"]
  end
  WX --> PGP
  WI --> PGP
  WX --> OBJ
  M["Metrics + alerts<br/>backlog age, stage latency,<br/>query p95, error rates"] -.-> API1 & Workers & PGM
```

The API, the OCR/extraction workers and the indexing workers are the same code with different
entrypoints and can be scaled independently; see [production-scale.md](production-scale.md).
