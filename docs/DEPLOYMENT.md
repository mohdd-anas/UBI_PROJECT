# Deployment readiness (prepared, not yet deployed)

Target chosen for the prototype: **one Render web service (paid instance, ≥ 1 CPU) running
the Docker image + Neon PostgreSQL with pgvector.** Nothing in the code is Render- or
Neon-specific; any host that runs a Docker image with `$PORT` and environment variables works.

## What runs where

| Piece | Where | Notes |
|---|---|---|
| API + built UI | the container (`uvicorn`, port `$PORT`) | UI is served from `app/static` (copied in by the Docker build) |
| Background worker | the same container (`python -m app.worker`, restart loop in `start.sh`) | jobs are leased in Postgres; a killed worker's jobs are reclaimed after the lease expires |
| Database, files, index, cache | Neon Postgres | uploaded bytes live in `document_blobs`; nothing is kept on the container filesystem |
| Embedding model | baked into the image at build time | no download at start-up |
| OCR | Tesseract inside the image | CPU-bound: ~5 s per scanned page per CPU (see the checklist timings) |

## Configuration (environment variables only)

| Variable | Production value |
|---|---|
| `DATABASE_URL` | Neon **direct** (non-pooled) URL in SQLAlchemy form: `postgresql+psycopg://USER:PASSWORD@HOST/DB?sslmode=require` — host secret |
| `APP_ENV` | `production` (forces Secure, HttpOnly, SameSite=Lax session cookies) |
| `LLM_PROVIDER` | `fake` (deterministic answerer; no paid model) |
| `PORT` | supplied by the host |
| `DEMO_PASSWORD` | only when seeding the demo tenants (one-off), host secret |

No credentials are in the repository. `.env` is git-ignored; `.env.example` lists every setting.

## Database migrations

`start.sh` runs `alembic upgrade head` before starting the worker and the API. With a single
instance this is the documented production method: every deploy migrates, then serves.
Migrations are additive and idempotent at the Alembic level (a second run is a no-op).
If the service is ever scaled to several instances, move the same command to the host's
one-off "pre-deploy" step so only one process migrates.

Seeding the demo tenants (once, after the first deploy): run
`DEMO_PASSWORD=… python -m app.seed` in a one-off shell of the service. It never overwrites
existing users.

## Health checks

- `GET /api/health` — liveness (no dependencies); use as the host health check.
- `GET /api/health/deep` — exercises Postgres, pgvector, Tesseract, PyMuPDF and the embedding
  model; reports versions only.

## Known constraints

- Worker and API share the instance's CPU; OCR-heavy uploads slow queries while they run.
  Production would run the worker as a separate service (same image, `python -m app.worker`).
- Use Neon's direct endpoint, not the pooled (PgBouncer, transaction mode) one: psycopg 3
  prepares repeated statements server-side, which transaction pooling can break. The app's
  own pool (5 + 5 connections) is small enough for the direct endpoint.
