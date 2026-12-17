# Deployment

Live demo: **one Render Free web service** running this repository's `Dockerfile` (branch
`main`) + **Neon Free PostgreSQL with pgvector**. Nothing in the code is Render- or
Neon-specific: any host that runs a Docker image and supplies `$PORT` and environment
variables works.

## What runs where

| Piece | Where | Notes |
|---|---|---|
| API + built UI | the container (`uvicorn`, port `$PORT`) | UI served from `app/static` (copied in by the Docker build) |
| Background worker | the same container (`python -m app.worker`, restart loop in `start.sh`) | jobs are leased in PostgreSQL; a killed worker's jobs are reclaimed after the lease expires |
| Database, files, index, cache | Neon PostgreSQL | uploaded bytes live in `document_blobs`; nothing is kept on the container filesystem |
| Embedding model | baked into the image at build time | no download at start-up |
| OCR | Tesseract inside the image | CPU-bound |

## Render configuration

| Setting | Value |
|---|---|
| Service type / runtime | Web Service, Docker, branch `main`, Dockerfile at the repository root |
| Docker command / pre-deploy command | empty (the image's `CMD ["./start.sh"]` runs migrations, the worker and the API) |
| Health check path | `/api/health` (no dependencies; do **not** use `/api/health/deep`, which loads the embedding model) |

| Environment variable | Value | Secret |
|---|---|---|
| `DATABASE_URL` | Neon **direct** (non-pooled) connection URL with `sslmode=require` (`postgresql://…` or `postgresql+psycopg://…`) | yes — entered only in the Render dashboard |
| `APP_ENV` | `production` (forces Secure, HttpOnly, SameSite=Lax session cookies) | no |
| `WORKER_CONCURRENCY` | `1` (0.1 CPU / 512 MB instance) | no |
| `LLM_PROVIDER` | unset or `fake` (deterministic answerer; no paid model) | no |
| `PORT` | supplied by Render — do not set | — |

Why the **direct** Neon endpoint: psycopg 3 prepares repeated statements server-side, which
PgBouncer in transaction mode can break, and the app's own pool (5 + 5 connections per process)
is small.

## Start-up and migrations

`backend/start.sh` logs timestamped markers (`[start …] boot started: user=… port=…`,
`alembic upgrade head: starting / done`, `worker: starting`, `uvicorn: starting`) and then:

1. `alembic upgrade head` — every deploy migrates, then serves. Migrations are additive; a
   second run is a no-op. If it fails, the container exits and the log shows the error. With
   more than one instance, move this command to a one-off pre-deploy step.
2. the worker, in a restart loop;
3. `uvicorn` on `0.0.0.0:$PORT` (`exec`, so it receives the platform's signals).

Measured locally under the same limits (512 MB, 0.1 CPU, emulated amd64): migrations on an
empty database ≈ 1.5 min, uvicorn listening after a few minutes, ≈ 150 MB resident at idle.

## Seeding the demo tenants (once)

Render Free has no shell, so seed from a local machine against the same Neon URL:

```bash
cd backend
read -rs 'DATABASE_URL?Neon direct URL: '; echo      # zsh; nothing echoed or saved in history
read -rs 'DEMO_PASSWORD?Demo password: '; echo
export DATABASE_URL DEMO_PASSWORD
uv run python -m app.seed                             # idempotent; never resets passwords
unset DATABASE_URL DEMO_PASSWORD
```

## Free-tier limitations (demo hosting, not design limits)

- The service sleeps after ~15 minutes without traffic; the next request waits for a cold start.
- 0.1 CPU: OCR of one scanned 300-DPI page measured ~158 s at 0.1 CPU vs ~5 s at 1 CPU; indexing
  shares the same CPU. Large uploads take minutes.
- The worker runs only while the service is awake; queued jobs are durable and continue later.
- 512 MB RAM: each process that loads the embedding model uses ~340 MB at peak (API and worker
  each load their own copy), so heavy concurrent use can restart the container. Jobs survive
  (leases + checkpoints).
- Neon Free autosuspends an idle database; the first query after that is slower.

The recommended production topology (separately scaled API, OCR and indexing workers,
object storage, managed PostgreSQL with replicas) is in `HLD/production-scale.md`.

## Health checks

- `GET /api/health` — liveness (no dependencies); the host health check.
- `GET /api/health/deep` — exercises PostgreSQL, pgvector, Tesseract, PyMuPDF and the embedding
  model; reports versions only.
