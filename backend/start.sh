#!/usr/bin/env bash
# Container entrypoint: migrate, run the worker under a restart loop, run the API.
# Host-agnostic: the only platform input is $PORT.
set -euo pipefail
cd "$(dirname "$0")"

alembic upgrade head

(
  while true; do
    python -m app.worker || echo "worker exited with $?; restarting in 5s" >&2
    sleep 5
  done
) &

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers
