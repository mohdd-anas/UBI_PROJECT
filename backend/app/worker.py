"""Background worker process.

Phase 0: only proves a second long-running process works in the deployment
environment by writing a heartbeat row. Job claiming is added in Phase 2.

Run with:  python -m app.worker
"""

import logging
import os
import signal
import socket
import threading
import uuid

from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine

log = logging.getLogger("practicedesk.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    stop = threading.Event()

    def _stop(signum, _frame):
        log.info("received signal %s, stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    log.info("worker %s started", worker_id)
    while not stop.is_set():
        try:
            with get_engine().begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO worker_heartbeats (worker_id, started_at, last_seen_at) "
                        "VALUES (:w, now(), now()) "
                        "ON CONFLICT (worker_id) DO UPDATE SET last_seen_at = now()"
                    ),
                    {"w": worker_id},
                )
        except Exception:  # keep running; DB may be briefly unavailable
            log.exception("heartbeat failed")
        stop.wait(settings.worker_heartbeat_seconds)
    log.info("worker %s stopped", worker_id)


if __name__ == "__main__":
    main()
