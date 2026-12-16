"""Background worker process: WORKER_CONCURRENCY job threads plus a heartbeat thread.

Run with:  python -m app.worker

Restart behaviour: all state is in PostgreSQL. Queued jobs wait; a job that was
running when the process died is reclaimed by any worker once its lease expires
(JOB_LEASE_SECONDS), and that interrupted run counts as one attempt.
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
from app.jobs.runner import process_one

log = logging.getLogger("practicedesk.worker")


def heartbeat_loop(worker_id: str, stop: threading.Event) -> None:
    interval = get_settings().worker_heartbeat_seconds
    while not stop.is_set():
        try:
            with get_engine().begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO worker_heartbeats (worker_id, started_at, last_seen_at) "
                        "VALUES (:w, now(), now()) ON CONFLICT (worker_id) DO UPDATE SET last_seen_at = now()"
                    ),
                    {"w": worker_id},
                )
        except Exception:  # keep running; DB may be briefly unavailable
            log.exception("heartbeat failed")
        stop.wait(interval)


def job_loop(slot_id: str, stop: threading.Event) -> None:
    poll = get_settings().worker_poll_seconds
    while not stop.is_set():
        try:
            claimed = process_one(slot_id)
        except Exception:  # DB outage etc.: back off, never die
            log.exception("job loop error")
            claimed = False
        if not claimed:
            stop.wait(poll)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    stop = threading.Event()

    def _stop(signum, _frame):
        log.info("received signal %s: finishing current stages, then exiting", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    threads = [threading.Thread(target=heartbeat_loop, args=(worker_id, stop), daemon=True)]
    threads += [
        threading.Thread(target=job_loop, args=(f"{worker_id}/{i}", stop), daemon=True)
        for i in range(settings.worker_concurrency)
    ]
    for t in threads:
        t.start()
    log.info("worker %s started with %d job slot(s)", worker_id, settings.worker_concurrency)
    for t in threads:
        t.join()
    log.info("worker %s stopped", worker_id)


if __name__ == "__main__":
    main()
