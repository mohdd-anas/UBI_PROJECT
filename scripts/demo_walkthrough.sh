#!/usr/bin/env bash
# Local reviewer walkthrough: a fresh demo database, the real API + worker + built UI, and the
# scripted browser walkthrough (frontend/e2e/walkthrough.mjs) driving Google Chrome.
#
# Needs: docker compose Postgres running (docker compose up -d db), uv, Node 20, Google Chrome,
# and the supplied fixtures (FIXTURES_DIR, default ./UBI_SDE_Dense_Demo_Fixtures).
# Only the database named practicedesk_demo is dropped and recreated.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8010}"
DEMO_DB=practicedesk_demo
export DATABASE_URL="postgresql+psycopg://practicedesk:practicedesk@localhost:5433/${DEMO_DB}"
export FIXTURES_DIR="${FIXTURES_DIR:-$ROOT/UBI_SDE_Dense_Demo_Fixtures}"
export LLM_PROVIDER=fake APP_ENV=development
# A random password is generated when none is given; it is passed to the browser script only.
export DEMO_PASSWORD="${DEMO_PASSWORD:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')}"
[ -d "$FIXTURES_DIR" ] || { echo "fixtures not found at $FIXTURES_DIR (set FIXTURES_DIR)"; exit 2; }

echo "==> fresh database $DEMO_DB"
(cd "$ROOT" && docker compose exec -T db psql -q -U practicedesk -d postgres \
  -c "DROP DATABASE IF EXISTS ${DEMO_DB} WITH (FORCE)" -c "CREATE DATABASE ${DEMO_DB}")
(cd "$ROOT/backend" && uv run alembic upgrade head >/dev/null && uv run python -m app.seed >/dev/null)

echo "==> build UI"
(cd "$ROOT/frontend" && npm run build >/dev/null)

echo "==> start API on :$PORT and the worker"
OUT="$ROOT/evaluation/output/walkthrough"
mkdir -p "$OUT"
rm -f "${OUT:?}"/*.png
cd "$ROOT/backend"
STATIC_DIR="$ROOT/frontend/dist" uv run uvicorn app.main:app --port "$PORT" >"$OUT/api.log" 2>&1 &
API=$!
uv run python -m app.worker >"$OUT/worker.log" 2>&1 &
WORKER=$!
trap 'kill $API $WORKER 2>/dev/null || true; wait 2>/dev/null || true' EXIT
for _ in $(seq 60); do curl -sf "http://localhost:$PORT/api/health" >/dev/null && break; sleep 1; done

echo "==> walkthrough"
cd "$ROOT/frontend"
BASE_URL="http://localhost:$PORT" OUT_DIR="$OUT" node e2e/walkthrough.mjs
