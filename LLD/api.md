# API, authentication and authorization

All endpoints are under `/api`, JSON in and out (uploads: `multipart/form-data`). The SPA is
served from the same origin, so no CORS is configured (cross-origin calls are not allowed).
FastAPI also serves the generated OpenAPI description at `/openapi.json` and `/docs`.

## Authentication and sessions

| Item | Implementation (`backend/app/routes/auth.py`, `security.py`) |
|---|---|
| Passwords | argon2id (`argon2-cffi`); 8–128 characters |
| Session | random 32-byte token (`secrets.token_urlsafe`) in cookie `pd_session`; only its SHA-256 is stored in `sessions`; lifetime 12 h (`SESSION_TTL_HOURS`) |
| Cookie flags | `HttpOnly`, `SameSite=Lax`, `Path=/`, **`Secure` whenever `APP_ENV=production`** (or `COOKIE_SECURE=true`) |
| CSRF | every `POST/PUT/PATCH/DELETE` under `/api/` must carry header `x-practicedesk-csrf: 1` (`main.py` middleware); browsers cannot add it to cross-site form posts, and cross-origin fetch with it needs a CORS preflight that is never granted |
| Logout | deletes the session row and the cookie |
| Signup | creates a **new** user and a **new** one-person firm (owner). Joining an existing firm requires an invite token created by that firm's owner/admin |

## Authorization dependencies (`backend/app/authz.py`)

| Dependency | Grants when | Otherwise |
|---|---|---|
| `get_current_user` | valid, unexpired session | 401 `Not authenticated` |
| `get_firm_context(firm_id)` | caller is a member of that firm | 403 `Not found or access denied` |
| `require_firm_admin` | member with role owner/admin | 403 |
| `get_client_context(client_id)` | the client's firm is **read from the database**; caller is a member of that firm **and** (owner/admin **or** assigned to the client) | 403 (same response for a non-existent id) |
| `require_client_admin` | as above, role owner/admin | 403 |

Every document, page, image, export, structured-data, query and history route depends on
`get_client_context`, and every SQL statement under it filters `firm_id = ctx.firm_id AND
client_id = ctx.client_id` again. A document id from another client therefore returns the same
403 as a random id (tests: `test_extraction_api.py`, `test_structured_api.py`,
`test_query_api.py`, `test_route_guards.py`, which also asserts that every tenant route
declares one of these dependencies).

| Role | Clients visible | Upload / ask | Manage clients, assignments, invites |
|---|---|---|---|
| owner, admin | all clients of the firm | yes | yes |
| accountant | assigned clients only | yes, in those clients | no |
| client_user | exactly one client | yes, in that client | no |

## Endpoints

### Health
| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | liveness, no dependencies — use as the host health check |
| GET | `/api/health/deep` | exercises PostgreSQL, pgvector, Tesseract, PyMuPDF and the embedding model; returns versions only (503 if any check fails) |

### Auth, firms, clients, invites
| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/auth/signup` | — | `{email, password, display_name}` plus **exactly one** of `firm_name` (new one-person practice) or `invite_token` (join the inviting firm) |
| POST | `/api/auth/login` | — | `{email, password}` → sets session cookie; 401 on bad credentials |
| POST | `/api/auth/logout` | session | 204 |
| GET | `/api/auth/me` | session | user + firms with role |
| GET | `/api/firms/{firm_id}` | member | firm |
| GET | `/api/firms/{firm_id}/clients` | member | clients the caller may open (all for admins, assigned for others) |
| POST | `/api/firms/{firm_id}/clients` | owner/admin | `{name}` → 201 new client workspace |
| GET | `/api/firms/{firm_id}/members` | owner/admin | members and roles |
| POST | `/api/firms/{firm_id}/invites` | owner/admin | `{email, role, client_id?}` → 201 with a one-time invite link (no email is sent) |
| POST | `/api/invites/accept` | session | `{token}` → join the inviting firm |
| GET | `/api/clients/{client_id}` | client access | client details |
| GET | `/api/clients/{client_id}/assignments` | owner/admin | assigned users |
| PUT / DELETE | `/api/clients/{client_id}/assignments/{user_id}` | owner/admin | assign / unassign (204); the user must be a member of the same firm (also enforced by a composite FK) |

### Documents (`/api/clients/{client_id}/documents`, client access required)
| Method | Path | Response |
|---|---|---|
| POST | `` (multipart, field `files`, 1–20 files) | **202** if any file was accepted, 200 if only duplicates; body `{results: [...], summary: {created, duplicate, rejected}}`. Each result: `filename, outcome (created / duplicate / rejected), http_status, document_id, job_id, status, sha256, duplicate, duplicate_of_filename, reason`. Returned before any extraction. |
| GET | `` | list with status payload per document |
| GET | `/{document_id}` | summary + event history |
| GET | `/{document_id}/status` | `{document_id, job_id, status, stage, searchable, completed_stages, failed_stage, error_code, error_message, retryable, attempts, max_attempts, next_attempt_at, ready_at}` |
| POST | `/{document_id}/retry` | 202, FAILED + retryable only; 409 otherwise (e.g. `UNREADABLE_FILE` is not retryable) |
| GET | `/{document_id}/file` | original bytes (`Content-Disposition: attachment`) |
| GET | `/{document_id}/pages` | per-page summary (1-based `page_no`, method, confidence, flags) |
| GET | `/{document_id}/pages/{page_no}` | transcription + layout (lines, words, boxes, status) + warnings |
| GET | `/{document_id}/pages/{page_no}/image` | PNG of the page, rotation applied; boxes are normalised to this image |
| GET | `/{document_id}/structured` | `practicedesk.structured/1`: type, fields, parties, line items, totals, reconciliation, warnings, evidence |
| GET | `/{document_id}/extraction[?download=true]` | `practicedesk.extraction_export/1`: document, summary, structured, warnings, all pages with layout and image URLs |

### Questions (`/api/clients/{client_id}`, client access required)
| Method | Path | Notes |
|---|---|---|
| POST | `/query` | body `{question (3–1000 chars), document_id?, follow_up_to?, no_cache?}`. `document_id` must belong to this client and be READY (409 `DOCUMENT_NOT_READY`); `follow_up_to` must be the caller's own query in this client (else 403) |
| GET | `/queries` | the caller's own question history in this client |
| GET | `/answer-provider` | which answer provider is active (deterministic by default) |

Query response:

```jsonc
{
  "query_id": "…", "created_at": "…",
  "status": "answered | not_found | conflict",
  "answer": "text with [n] citation markers",          // "Not found in the indexed documents." when unsupported
  "explanation": "…",                                   // gaps, conflicts, why something is not found
  "claims": [{"text": "…", "role": "answer | qualifier | gap", "citations": [1]}],
  "citations": [{
    "n": 1, "evidence_id": "E1", "chunk_id": 1001,
    "document_id": "…", "filename": "02_vendor_agreement_24_pages.pdf",
    "page_no": 13, "page_end": 13,
    "section": "13. Schedule C: … > 13.2 Operative requirement",
    "context": "Vendor Service Agreement (…) > 13. Schedule C: …",
    "kind": "clause | text | table_row | fact_card",
    "quote": "The parties agree that …",
    "line_ids": ["p13-l10", "…"], "bbox": [0.0454, 0.2641, 0.9476, 0.3165],
    "links": {"page": "/api/clients/{c}/documents/{d}/pages/13",
              "page_image": "/api/clients/{c}/documents/{d}/pages/13/image",
              "file": "/api/clients/{c}/documents/{d}/file"}
  }],
  "document_id": null, "index_version": 12,
  "provider": {"provider": "extractive", "model": "…", "external_model_available": false, …},
  "timings_ms": {"retrieval": 30, "answer": 900, "total": 930},
  "retrieval": {"method": "…", "scope": "…", "ranked": [...], "selected_evidence": [...], "rejected_claims": [...]},
  "cache": {"status": "MISS | HIT | BYPASS", "index_version": 12, "key_prefix": "3f9a…",
            "ttl_seconds": 86400, "cached_at": null, "expires_at": null}
}
```

## Error model

| HTTP | When |
|---|---|
| 400 | invalid request semantics (e.g. fault injection on a server where it is disabled) |
| 401 | no / expired session; wrong email or password |
| 403 | `Not found or access denied` — no access **or** the id does not exist (indistinguishable on purpose); missing CSRF header |
| 409 | document not READY for a document-scoped question; retry of a non-failed or non-retryable document; workspace PDF / document limit reached |
| 413 | request too large or too many files; per file: `FILE_TOO_LARGE` (> 20 MB) |
| 415 | upload is not `multipart/form-data`; per file: `UNSUPPORTED_TYPE` (not PDF/PNG/JPEG by magic bytes) |
| 422 | validation error (FastAPI/Pydantic), no files, per file `EMPTY_FILE` |
| 5xx | unexpected server error: generic message only, no stack trace in the response |

Processing errors are not HTTP errors: they are recorded on the document
(`status = FAILED`, `failed_stage`, `error_code`, `error_message`) — e.g. `UNREADABLE_FILE`,
`ENCRYPTED_PDF`, `EMPTY_DOCUMENT`, `IMAGE_TOO_LARGE`, `EXTRACTION_ERROR`,
`STRUCTURING_ERROR`, `INDEXING_ERROR`, `RETRIES_EXHAUSTED`.
