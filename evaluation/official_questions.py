"""Ask the brief's official questions and a few unsupported ones against the dev database
(run evaluation/load_fixtures.py first) and print the answer, status and citations.
Deterministic extractive answerer; no external model. Usage (from backend/):
    uv run python ../evaluation/official_questions.py
The pass/fail assertions for the same questions are in tests/test_fixture_retrieval.py.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import text  # noqa: E402

from app.db import get_engine  # noqa: E402
from app.retrieval.service import ask  # noqa: E402

CASES = [
    ("Juniper Transit", "Who supplied our steel stock, timber and safety shoes? "
                        "What GSTIN is listed for the timber supplier?"),
    ("Meridian Venue Works", "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?"),
    ("Cedar Fulfilment", "What is the claim deadline for a delayed temperature-controlled shipment? "
                         "Does the service notice state a different deadline, or does the agreement supply it?"),
    ("Cedar Fulfilment", "What is the insurance policy number for shipment TC-7713?"),
    ("Juniper Transit", "What is the bank account number of Northforge Steelworks?"),
    ("Meridian Venue Works", "What is the capital of France?"),
]


def main() -> None:
    with get_engine().connect() as conn:
        for client, question in CASES:
            c = conn.execute(text("SELECT id, firm_id FROM clients WHERE name = :n"), {"n": client}).one()
            r = ask(conn, SimpleNamespace(firm_id=c.firm_id, client_id=c.id), question)
            print(f"\n[{client}] {question}\nstatus: {r['status']}\n{r['answer']}")
            if r.get("explanation"):
                print(f"explanation: {r['explanation']}")
            for ct in r["citations"]:
                print(f"  [{ct['n']}] {ct['filename']} p.{ct['page_no']}"
                      f"{' — ' + ct['section'] if ct['section'] else ''}")


if __name__ == "__main__":
    main()
