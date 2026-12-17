# Production scale: thousands of accountants

This is the **recommended production architecture** and capacity plan. It reuses the
prototype's code and data model; the changes are mostly deployment topology, storage location
and operational signals. Per-page costs below are **measured** on this codebase
(`docs/REQUIREMENTS_CHECKLIST.md` → timings); traffic figures are **assumptions**.

## 1. Assumptions

| Quantity | Assumption | Notes |
|---|---|---|
| Firms | 1,500 | mostly 1–10 person practices, a few with 50+ |
| Accountants (registered) | 5,000 | |
| Daily active | 40 % → 2,000 | |
| Peak concurrently active | 30 % of registered in filing week → 1,500 | |
| Client workspaces | 20 per accountant → ~100,000 | |
| Document inflow (normal day) | 10 documents per active accountant → 20,000 docs/day | |
| Pages per document | 3 on average (invoices 1–3, agreements 20+) → 60,000 pages/day | |
| Filing-week peak | 3× normal, 15 % of a day's pages in the peak hour | → 27,000 pages in the peak hour ≈ 7.5 pages/s |
| Scanned share | 40 % of pages need OCR | |
| Query traffic | 20 questions per concurrently active user per hour | → 30,000 questions/h ≈ 8–10 questions/s at peak |
| Repeat-question share | 20–30 % (same team, same client, same filing questions) | served from the query cache |

## 2. Capacity plan

Measured per-page CPU cost (1 vCPU, production image): **~2 s per digital page**
(PyMuPDF table detection dominates) and **~5 s per scanned page** (Tesseract at 300 DPI);
structuring < 0.1 s per document; embedding ~1 s per 200 chunks.

| Workload | Calculation | Peak need |
|---|---|---|
| Extraction/OCR | 7.5 pages/s × (0.6 × 2 s + 0.4 × 5 s) = 7.5 × 3.2 CPU-s | **~24 vCPU** busy at peak hour; provision ~32 vCPU of OCR workers (headroom), scale to ~6 vCPU off-peak |
| Indexing (embeddings) | ~9 chunks/page → 68 chunks/s × 5 ms | **~1 vCPU** (+ DB write I/O) |
| Query answering | 10 q/s × (≈ 25 ms retrieval DB + up to ~1 s CPU for passage answers) × 70 % cache misses | **~8 vCPU** of API capacity; p95 target < 2 s |
| Query cache HITs | 1 indexed UPDATE … RETURNING (~2–3 ms) | negligible |
| Uploads (API) | 20,000 docs/day, 20 MB max each, stream to object storage | network-bound; 2–4 API pods are plenty |

Storage growth (assuming ~300 KB per document, ~9 chunks per page, 384-dim float vectors):

| Data | Per day | Per year |
|---|---|---|
| Original files | 20,000 × 300 KB ≈ 6 GB | ~2 TB → **object storage**, not PostgreSQL |
| Chunks (text + vector + tsvector) | 540,000 chunks × ~3 KB ≈ 1.6 GB | ~600 GB |
| Page layouts (JSONB) | 60,000 pages × ~30 KB ≈ 1.8 GB | ~650 GB (compressible; can move cold layouts to object storage) |

## 3. What scales separately

| Component | Scales on | How |
|---|---|---|
| **API pods** | request rate, p95 latency, CPU | stateless (session in PostgreSQL); horizontal autoscaling behind a load balancer |
| **OCR / extraction workers** | queue depth and age for `inspect/extract` stages | same image, `python -m app.worker`; CPU-only nodes; can run on spot/preemptible capacity because leases make a killed job safe |
| **Index / embedding workers** | queue depth for the `index` stage | separate pool (or a stage filter) so cheap indexing is never stuck behind long OCR |
| **PostgreSQL** | connections, write IOPS, storage | primary for writes + read replicas for search/history; PgBouncer in **session** mode (psycopg prepares statements) |
| **Vector search** | chunks per client | exact scan per client today; add pgvector HNSW and partition `chunks` by `firm_id` hash when clients exceed ~100k chunks |
| **Object storage** | bytes | originals and rendered page images move out of `document_blobs`; DB keeps the SHA-256 key |

Today the worker runs every stage of a job in sequence. Splitting OCR and indexing into
separate pools is a configuration change of *which stages a worker claims* (the stage
checkpoint column already records progress), not a redesign.

## 4. Per-tenant fairness: one busy firm must not starve others

Implemented today (`backend/app/jobs/queue.py`, `CLAIM_SQL`):

- A worker claims the job of the **least-busy firm first** (`ORDER BY running jobs of that firm,
  run_after, created_at`), so a firm with 500 queued files does not block a firm with one.
- **Per-firm running cap** (`PER_FIRM_MAX_RUNNING`, default 1): a firm cannot hold more than N
  worker slots at once. Test: `test_busy_firm_does_not_starve_another_firm`.
- Upload limits bound the work one request can create: 20 files × 20 MB per request,
  100 pages per PDF, 40 MP per image, 50 PDFs / 200 documents per client workspace.

Production additions:

- Make the cap proportional (e.g. ≤ 10 % of the OCR pool per firm, minimum 1) and charge
  **pages**, not jobs, so one 100-page agreement counts more than one invoice.
- A per-firm daily page quota with a clear "queued: over today's allowance" status.
- A priority lane for small documents (≤ 2 pages) so interactive uploads finish quickly
  during a bulk import.

## 5. Detecting a growing backlog or slower queries

All signals can be computed from existing tables; production would export them as metrics:

| Signal | Source | Alert when |
|---|---|---|
| Queue depth by stage and firm | `jobs` where `status='queued'` | depth grows for 10 min while workers are saturated |
| **Age of the oldest queued job** | `min(run_after)` of queued jobs | > 5 min normal / > 15 min filing week → scale OCR workers |
| Stage latency (p50/p95 per page) | `document_pages.extract_ms`, `document_structures.structure_ms`, `document_events` timestamps | p95 per scanned page > 2× baseline |
| Failure rate by stage and error code | `documents.failed_stage`, `error_code`, `document_events` | spike in transient failures (dependency trouble) |
| Expired leases / reclaimed jobs | `document_events` `LEASE_EXPIRED_RECLAIMED` | any sustained rate (workers crashing / OOM) |
| Live workers | `worker_heartbeats.last_seen_at` | fewer live workers than expected |
| Query latency | `timings_ms.retrieval`, `timings_ms.answer` returned with every answer | p95 retrieval > 200 ms or total > 2 s |
| Cache hit rate | `query_cache.hit_count`, `cache.status` | sudden drop (an index-version storm or key change) |

## 6. Dependency failures

| Dependency | Slow / unavailable behaviour |
|---|---|
| **Tesseract / OCR** (local) | a job that raises is retried with exponential backoff (15 s, 30 s …, 3 attempts), then FAILED with `failed_stage = EXTRACTION`; a corrupt file fails **permanently** at once (no retries); other jobs continue. A worker that hangs or dies loses its lease (300 s) and the job is reclaimed; the crashed run counts as an attempt, so no infinite loop. |
| **Embedding model** (local) | failure in the index stage → retry, then FAILED with `failed_stage = INDEXING`; the document never becomes READY, so nothing half-indexed is served. |
| **External vision / LLM** (optional, off by default) | bounded calls per page; any error or timeout falls back to the deterministic path — flags stay flagged (`VISION_UNAVAILABLE`), answers come from the extractive answerer. The grounding validator applies to every provider. |
| **PostgreSQL** | API returns 5xx; workers back off and keep polling (they never die on a DB error); `pool_pre_ping` replaces dropped connections. In production: managed HA primary with failover. |

## 7. Storage, indexing and cost trade-offs

| Decision | Prototype | Production | Trade-off |
|---|---|---|---|
| Original files | `bytea` in PostgreSQL | object storage (S3/GCS), SHA-256 key | DB backup size and cost vs one more dependency |
| Queue | PostgreSQL table | keep PostgreSQL until ~50 jobs/s sustained; then a dedicated queue | one transactional store (job + document state change atomically) vs throughput ceiling |
| Vector index | exact scan inside one client's rows | pgvector HNSW + partitioning by firm | exact = perfect recall and no build cost at small sizes; HNSW needed for very large clients |
| Separate vector DB | no | not planned | tenant filters and READY joins stay in one SQL statement; a second store would need its own tenant enforcement and consistency with READY |
| Embedding model | local ONNX on CPU | same (≈ 1 vCPU at peak) | free and private vs slightly lower quality than large hosted models |
| OCR | Tesseract on CPU | same, on spot/preemptible nodes | ~5 CPU-s per scanned page is the dominant cost; preemptible capacity is safe because of leases + checkpoints |
| LLM answering | off (deterministic) | optional per firm, with the same grounding validator | cost per question and data-sharing vs answer fluency |
| Query cache | PostgreSQL table, 500 rows / client, 24 h TTL | same, plus periodic sweep | an extra write per miss vs ms-level repeats; no extra service |

Rough monthly cost at the assumed scale (cloud list prices, order of magnitude): OCR workers
~32 vCPU at peak but ~8 vCPU average with autoscaling and spot pricing is the largest compute
line; PostgreSQL (HA, ~1–2 TB in year one) is the largest fixed line; object storage for ~2 TB
per year is small. LLM calls, if enabled, would dominate per-question cost, which is why the
default answerer is deterministic.

## 8. Reliability and observability summary

- **Durability**: every job, stage checkpoint and document state is in PostgreSQL; restarts
  lose at most the in-flight stage of each running job, which is retried.
- **Idempotency**: upload dedupe on `(client_id, sha256)`; one job per document; stage writes
  replace their previous output; READY + `index_version` change atomically.
- **Bounded work**: 3 attempts, exponential backoff, leases, per-firm caps, input limits.
- **Isolation**: tenant columns + composite foreign keys + scoped SQL + authorization before
  any cache lookup.
- **Observability**: per-document event log (`document_events`), per-page and per-stage
  timings, worker heartbeats, per-answer timings and cache status; production adds metrics
  export, dashboards and alerts on the signals in section 5.
