# Practice Desk — Low-Level Design

Everything here describes the code as it is in this repository. File references are relative
to the repository root.

| Document | Contents |
|---|---|
| this file | module map, document state machine, upload-to-search sequence diagram |
| [data-model.md](data-model.md) | tables, tenant constraints, indexes |
| [api.md](api.md) | authentication/session model, authorization dependencies, API contracts, error model |
| [processing.md](processing.md) | upload validation, SHA-256 deduplication, blob storage, job queue, leases, retry/backoff, idempotency, extraction pipeline, structured output, evidence representation |
| [retrieval.md](retrieval.md) | chunk schema, embeddings/indexing, hybrid retrieval, answer validation, citation mapping, query cache (key, scope, invalidation) |

## Module map

| Path | Responsibility |
|---|---|
| `backend/app/main.py` | FastAPI app, CSRF guard, health endpoints, SPA static files |
| `backend/app/authz.py` | `get_current_user`, `get_firm_context`, `get_client_context`, admin variants |
| `backend/app/security.py` | argon2 password hashing, random session/invite tokens (SHA-256 stored) |
| `backend/app/routes/*.py` | HTTP routes: auth, firms, clients, invites, documents, query |
| `backend/app/documents/ingest.py` | upload validation, type sniffing, SHA-256 dedupe, enqueue |
| `backend/app/jobs/queue.py` | claim (SKIP LOCKED, per-firm cap), lease assertion, backoff, manual retry |
| `backend/app/jobs/runner.py` | runs one job through the stages, classifies failures |
| `backend/app/jobs/stages.py` | the four stages (`inspect`, `extract`, `structure`, `index`) with compute/write split |
| `backend/app/worker.py` | worker process: N job threads + heartbeat, graceful SIGTERM |
| `backend/app/extraction/` | rendering, text layer, OCR, orientation, tables, legibility flags, page layout model |
| `backend/app/structuring/` | classification, fields, parties, GSTIN checks, line items, totals, reconciliation |
| `backend/app/indexing/` | chunker, FastEmbed embedder, chunk store |
| `backend/app/retrieval/` | hybrid search, extractive answerer, grounding validator, service, query cache |
| `backend/app/llm/` | answer/vision/field provider interfaces (deterministic default, optional external) |
| `backend/migrations/versions/` | schema (0001–0007) |
| `frontend/src/` | React SPA: login, client switcher, documents, inspector, ask, evidence viewer |

## Document state machine

`documents.status` is a PostgreSQL enum (`QUEUED, PROCESSING, READY, FAILED`).
`documents.current_stage` shows the active stage while PROCESSING and the UI displays it as the
status (`EXTRACTING`, `STRUCTURING`, `INDEXING`). `documents.failed_stage` is an enum
(`EXTRACTION, INDEXING`) that says where a failure happened.

```mermaid
stateDiagram-v2
  [*] --> QUEUED: upload accepted (202)<br/>document + blob + job in one txn
  QUEUED --> PROCESSING: worker claims job<br/>(attempts + 1, lease 300 s)
  state PROCESSING {
    [*] --> EXTRACTING: stages inspect, extract
    EXTRACTING --> STRUCTURING: checkpoint
    STRUCTURING --> INDEXING: checkpoint
  }
  PROCESSING --> READY: publish txn — chunks committed,<br/>job succeeded, client index_version + 1
  PROCESSING --> QUEUED: transient error, attempts left<br/>(run_after = now + backoff)
  PROCESSING --> PROCESSING: lease expired → reclaimed by another worker<br/>(crashed attempt counted)
  PROCESSING --> FAILED: permanent error, or attempts exhausted<br/>failed_stage = EXTRACTION | INDEXING
  FAILED --> QUEUED: POST …/retry (retryable failures only)<br/>attempts reset, resumes from first incomplete stage
  READY --> [*]
```

Stage → failure kind: `inspect`, `extract`, `structure` → `EXTRACTION`; `index` → `INDEXING`.

**READY means indexed and searchable.** Only the publish transaction sets READY, and it does so
only after the `index` stage has committed the document's chunks and embeddings.

## Upload-to-search sequence

```mermaid
sequenceDiagram
  autonumber
  actor U as Accountant (browser)
  participant API as FastAPI
  participant AZ as authz.get_client_context
  participant DB as PostgreSQL + pgvector
  participant W as Worker thread
  participant X as Extraction (PyMuPDF / Tesseract)
  participant E as FastEmbed (ONNX)

  U->>API: POST /api/clients/{c}/documents (multipart files, CSRF header, session cookie)
  API->>AZ: resolve session → user; client → firm (from DB); membership + assignment
  AZ-->>API: ClientContext(firm_id, client_id, role) or 403
  API->>API: per file: size ≤ 20 MB, type from magic bytes, SHA-256
  API->>DB: SELECT documents WHERE client_id = c AND sha256 = h
  alt same bytes already in this client
    DB-->>API: existing document
    API-->>U: 200 {duplicate: true, document_id (existing)}
  else new bytes
    API->>DB: BEGIN; INSERT documents (QUEUED), document_blobs, jobs, events; COMMIT
    API-->>U: 202 {document_id, job_id, status: QUEUED}
  end
  loop UI polls every 1 s while work is active
    U->>API: GET /api/clients/{c}/documents
    API-->>U: status + current_stage
  end
  W->>DB: claim: UPDATE jobs … FOR UPDATE SKIP LOCKED (least-busy firm first, per-firm cap)
  DB-->>W: job (attempt n, lease_until)
  W->>DB: read blob (short read txn)
  W->>X: inspect + extract pages (no DB transaction open)
  X-->>W: per-page transcription, layout, boxes, confidence, flags
  W->>DB: BEGIN; assert lease; write document_pages; checkpoint; COMMIT
  W->>W: structure (fields, parties, line items, reconciliation)
  W->>DB: BEGIN; assert lease; replace structured rows; checkpoint; COMMIT
  W->>E: chunk + embed passages
  W->>DB: BEGIN; assert lease; replace chunks (tsvector + vector); checkpoint; COMMIT
  W->>DB: BEGIN; assert lease; documents READY; jobs succeeded; clients.index_version + 1; COMMIT
  U->>API: POST /api/clients/{c}/query {question}
  API->>AZ: same authorization
  API->>DB: cache lookup (firm, client, key incl. new index_version) → MISS
  API->>DB: hybrid search WHERE firm_id AND client_id AND documents.status = 'READY'
  DB-->>API: ranked evidence (now including the new document)
  API->>API: extractive answer → grounding validation → citations
  API->>DB: INSERT queries (history), INSERT query_cache
  API-->>U: answer, citations (document, page, section, quote, bbox, links), cache MISS
```
