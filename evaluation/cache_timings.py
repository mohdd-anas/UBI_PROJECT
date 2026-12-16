"""MISS vs HIT timings for repeated questions on the dev database (fixtures loaded with
evaluation/load_fixtures.py). Each case is asked once with no_cache (a fresh computation
that also refreshes the entry), then twice normally (HIT). Usage (from backend/):
    uv run python ../evaluation/cache_timings.py
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import text  # noqa: E402

from app.db import get_engine  # noqa: E402
from app.indexing.embed import get_embedder  # noqa: E402
from app.retrieval.cache import answer_with_cache  # noqa: E402

CASES = [
    ("Cedar deadline", "Cedar Fulfilment", "What is the claim deadline for a delayed temperature-controlled shipment?"),
    ("Meridian party question", "Meridian Venue Works",
     "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?"),
    ("Cedar not found", "Cedar Fulfilment", "What is the insurance policy number for shipment TC-7713?"),
]


def main() -> None:
    get_embedder().query("warm up")  # model load is not part of either number
    print(f"{'case':26} {'fresh: retrieval':>17} {'answer':>8} {'total':>8} {'HIT total':>10} {'HIT 2':>7}")
    with get_engine().connect() as conn:
        for label, client, q in CASES:
            c = conn.execute(text("SELECT id, firm_id FROM clients WHERE name = :n"), {"n": client}).one()
            ctx = SimpleNamespace(firm_id=c.firm_id, client_id=c.id)
            fresh = answer_with_cache(conn, ctx, q, no_cache=True)
            h1 = answer_with_cache(conn, ctx, q)
            h2 = answer_with_cache(conn, ctx, q)
            assert (fresh["cache"]["status"], h1["cache"]["status"], h2["cache"]["status"]) == ("BYPASS", "HIT", "HIT")
            t = fresh["timings_ms"]
            print(f"{label:26} {t['retrieval']:>15.0f}ms {t['answer']:>6.0f}ms {t['total']:>6.0f}ms "
                  f"{h1['timings_ms']['total']:>8.1f}ms {h2['timings_ms']['total']:>5.1f}ms  ({fresh['status']})")


if __name__ == "__main__":
    main()
