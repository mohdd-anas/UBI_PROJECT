#!/usr/bin/env bash
# Container entrypoint: migrate, run the worker under a restart loop, run the API.
# Host-agnostic: the only platform input is $PORT.
set -euo pipefail
cd "$(dirname "$0")"

# Timestamped startup markers on stdout. Never print DATABASE_URL or other secrets.
log() { echo "[start $(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }

log "boot started: user=$(id -un) port=${PORT:-8000}"

log "alembic upgrade head: starting"
alembic upgrade head
log "alembic upgrade head: done"

log "worker: starting background worker (restart loop)"
(
  while true; do
    python -m app.worker || echo "worker exited with $?; restarting in 5s" >&2
    sleep 5
  done
) &

log "uvicorn: starting on 0.0.0.0:${PORT:-8000}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers
