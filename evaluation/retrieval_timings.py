"""Retrieval vs answer timings on the dev database (run evaluation/load_fixtures.py first).
Deterministic extractive answerer; no external model. Usage (from backend/):
    uv run python ../evaluation/retrieval_timings.py [repeats]
"""

import statistics
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import text  # noqa: E402

from app.db import get_engine  # noqa: E402
from app.indexing.embed import get_embedder  # noqa: E402
from app.retrieval.service import ask  # noqa: E402

CASES = [
    ("workspace (3 suppliers)", "Juniper Transit", "Who supplied our steel stock, timber and safety shoes?"),
    ("party + registration", "Meridian Venue Works",
     "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?"),
    ("long agreement clause", "Cedar Fulfilment", "What is the claim deadline for a delayed temperature-controlled shipment?"),
    ("exact GSTIN", "Meridian Venue Works", "Which entries list GSTIN 05DEMOX0830D1ZX?"),
    ("exact name", "Juniper Transit", "Northforge Steelworks"),
    ("not found", "Cedar Fulfilment", "What is the insurance policy number for shipment TC-7713?"),
]


def main(repeats: int = 5) -> None:
    t = __import__("time").perf_counter()
    get_embedder().query("warm up")
    print(f"embedding model load + first query: {(__import__('time').perf_counter() - t) * 1000:.0f} ms (once per process)")
    with get_engine().connect() as conn:
        chunks = dict(conn.execute(text(
            "SELECT cl.name, count(c.id) FROM clients cl LEFT JOIN chunks c ON c.client_id = cl.id GROUP BY cl.name")).all())
        print("chunks per client:", chunks)
        print(f"{'case':26} {'retrieval ms (median)':>22} {'answer ms':>10} {'status':>10}")
        for label, client, q in CASES:
            c = conn.execute(text("SELECT id, firm_id FROM clients WHERE name = :n"), {"n": client}).one()
            ctx = SimpleNamespace(firm_id=c.firm_id, client_id=c.id)
            runs = [ask(conn, ctx, q) for _ in range(repeats)]
            ret = statistics.median(r["timings_ms"]["retrieval"] for r in runs)
            ans = statistics.median(r["timings_ms"]["answer"] for r in runs)
            print(f"{label:26} {ret:>22.0f} {ans:>10.0f} {runs[0]['status']:>10}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 5)
