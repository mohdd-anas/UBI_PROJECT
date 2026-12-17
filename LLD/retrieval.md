# Indexing, retrieval, answers, citations and the query cache

## 1. Chunk schema (`backend/app/indexing/chunks.py`, `CHUNKER_VERSION = "chunk/1"`)

Chunks are built from the stored page layouts and the structured result of one document.
Each chunk is a unit of **evidence**, not a fixed-size window.

| `kind` | Built from | Example `text` |
|---|---|---|
| `clause` | text under a numbered heading (`13.2 Operative requirement`), one clause per chunk; long clauses split only at paragraph breaks (≤ 1,400 chars) | "The parties agree that for a delayed temperature-controlled shipment, a remedy request must be received within 14 calendar days…" |
| `text` | paragraphs under an unnumbered heading or no heading | notice paragraphs |
| `table_row` | one row of an extracted table, written as `Header: value \| Header: value` | a register row with its GSTIN, document no., amounts |
| `fact_card` | **only** validated structured fields: seller, manufacturer, buyer, consignee, GST registrant, document summary — each with that field's evidence | "Seller (supplier) on invoice NST-441 dated 2026-12-02: Northforge Steelworks. Seller (supplier) GSTIN: … Goods on this invoice: …" |

Columns kept with every chunk: `firm_id`, `client_id`, `document_id`, 1-based `page_no` /
`page_end`, `section_path[]` (e.g. `["13. Schedule C: …", "13.2 Operative requirement"]`),
`context` (document title + section headings), `line_ids[]`, `bbox` on its first page, `meta`
(party role/name/GSTIN/goods for fact cards), `tsv` (full-text vector of section + text),
`embedding vector(384)`, `embed_model`, `chunker_version`.

Repeated page furniture (running headers, "Page 3 of 24") found on at least half of the pages
is left out of chunks.

## 2. Embeddings and indexing

- Model: FastEmbed `BAAI/bge-small-en-v1.5` (ONNX, CPU, 384 dims), baked into the Docker
  image, loaded lazily once per process. Passages use the model's passage instruction, queries
  its query instruction. The dimension is checked at load (must be 384).
- The `index` stage computes chunks and embeddings without a DB transaction open, then in one
  transaction (under the job lease) **deletes the document's old chunks and inserts the new
  ones**; a failure rolls back everything (no partial index).
- Publish sets READY and bumps `clients.index_version` in a separate transaction after the
  chunks are committed. Until then the chunks exist but are invisible to search.
- Indexes: GIN on `tsv`; btree (`firm_id`, `client_id`, `document_id`). Vector search is an
  exact cosine scan over **one client's** READY chunks (no ANN index; see HLD for when to add
  HNSW).

## 3. Hybrid retrieval (`backend/app/retrieval/search.py`)

`Scope(firm_id, client_id, document_id?)` can only be built from an authorized
`ClientContext`; every statement includes:

```sql
FROM chunks c JOIN documents d
  ON d.id = c.document_id AND d.firm_id = c.firm_id AND d.client_id = c.client_id
WHERE c.firm_id = :firm AND c.client_id = :client AND d.status = 'READY'
  [AND c.document_id = :document]
```

| List | Query | Up to |
|---|---|---|
| keyword | PostgreSQL full-text: OR of the question's content words (stop words removed), ranked by `ts_rank` | 40 candidates |
| vector | `ORDER BY c.embedding <=> :query_vector` (cosine distance) | 40 candidates |
| exact identifiers | identifiers in the question (GSTINs, document numbers, codes) matched as substrings | 40 candidates |

**Fusion**: Reciprocal Rank Fusion, `score = Σ 1 / (60 + rank)` over the lists; an exact
identifier hit adds one more first-place contribution. Selection takes at most 3 chunks per
document in a first pass, then fills up to **8 evidence items** (E1…E8). For questions about a
party role (supplier, manufacturer, registrant, buyer, consignee) the matching fact cards of the
client are added. The full agreement is never sent as context.

Why the buried clause wins: the operative clause is its own chunk containing all the question's
distinctive terms ("delayed temperature-controlled shipment", "deadline/within … days"), so
it ranks first in both keyword and vector lists, whereas the general section on page 1 and
nearby decoys match only some terms (`test_cedar_buried_clause_outranks_decoys`,
`test_buried_clause_outranks_general_and_nearby_decoys`).

## 4. Answering (`backend/app/retrieval/extractive.py`, `backend/app/llm/answer.py`)

The default provider is **deterministic and extractive** (no model, no API key):

- **Party mode** (the question asks *who supplied / manufactured …*, or for a GSTIN): the
  question is split into clauses (sentences, commas, `and who/what…`); each clause gets roles,
  topics (goods words) and whether a GSTIN is asked. Answers come **only from fact cards of the
  asked role** whose goods/name match the topics. A GSTIN is reported only from that party's
  own card; for a manufacturer without one, only from a GST-registration card with the **same
  legal name** — never from the seller. A GSTIN that fails the format check is reported *as
  read* with "needs review". A role that is not printed → gap → possibly "not found".
- **Passage mode** (other questions): sentences of the evidence are ranked by embedding
  similarity and term overlap; the requested kind of value (duration, date, amount,
  identifier) must be present in the sentence. Qualifiers are added when a sentence in the
  same clause states precedence ("overrides …") or when a document says it does **not** set
  the value ("does not change or state the filing deadline"). Two different values without a
  precedence statement → `status = conflict` with both citations.
- An optional external model provider (`LLM_PROVIDER=anthropic`, off by default) receives only
  the retrieved evidence; any error falls back to the extractive provider.

## 5. Answer validation (`backend/app/retrieval/grounding.py`) — every provider

1. Every citation must reference an evidence id retrieved **in this request** for this
   (firm, client, READY) scope; unknown ids are rejected.
2. Every claim must cite at least one evidence item.
3. Every identifier/number in a claim (GSTINs, document numbers, amounts, day counts) must
   literally appear in the cited evidence text.
4. If no answering claim survives → `status = not_found`, answer
   **"Not found in the indexed documents."** Rejected claims are listed in the retrieval trace.

## 6. Citation mapping

Evidence item `E{i}` → citation `n` (numbering in order of first use in the answer):

| Citation field | Source |
|---|---|
| `document_id`, `filename` | chunk's document |
| `page_no`, `page_end` | chunk's 1-based pages |
| `section` | `section_path` joined with ` > ` |
| `context` | document title + section headings |
| `quote` | the sentence(s) used, or the chunk text (≤ 600 chars) |
| `line_ids`, `bbox` | chunk's source lines and box on `page_no` (normalised to the served page image) |
| `links.page`, `links.page_image`, `links.file` | `/api/clients/{client}/documents/{doc}/pages/{n}[ /image]`, `/file` — the same authorized routes as the rest of the API |

A copied citation link opened by someone without access to that client returns 403, the same
as a random id (`test_citation_links_open_only_for_authorized_users`). The UI evidence viewer
loads `page_image` and draws `bbox` and the cited lines.

## 7. Query cache (`backend/app/retrieval/cache.py`, table `query_cache`)

What is reused: the complete grounded result of `POST /query` (status, answer, claims,
citations, retrieval trace). A HIT skips retrieval, ranking and answering.

| Aspect | Rule |
|---|---|
| Order | **authorization first** (session, client access, document filter belongs to the client and is READY, follow-up ownership), then cache lookup |
| Normalisation | lower-case, collapse whitespace, strip trailing `? . !`; a follow-up includes the previous question's text |
| Key | `SHA-256(JSON{firm, client, index_version, normalised question, document filter, versions})` with `versions = {RETRIEVAL_VERSION, CHUNKER_VERSION, EMBED_MODEL, answer provider:model, ANSWER_VERSION}` |
| Scope | rows store `firm_id`, `client_id`; lookup filters on those columns **and** the key (`UNIQUE (firm_id, client_id, cache_key)`) |
| Lifetime | `QUERY_CACHE_TTL_SECONDS` = 24 h; expired rows never HIT |
| Size | `QUERY_CACHE_MAX_PER_CLIENT` = 500; least recently used rows of that client removed on write |
| Invalidation | a document becoming READY bumps `index_version` → new key → MISS. A result computed while `index_version` changed is not stored. A HIT is served only if every cited document is still READY. Version changes (retrieval, chunker, embedding model, provider, answer) change the key. |
| Bypass | `no_cache: true` → recompute, report `BYPASS`, refresh the stored entry; `QUERY_CACHE_ENABLED=false` → always `BYPASS`, nothing stored |
| Not found | "not found" results are cached too, and are invalidated like any other result when a new document is published |
| Visibility | response `cache: {status: HIT/MISS/BYPASS, index_version, key_prefix, cached_at, expires_at, ttl_seconds}`; the UI shows the status next to the answer |

The cache is per client, not per user: two authorized users of the same client share entries
(the result contains only that client's evidence); each user's question history (`queries`)
stays separate.
