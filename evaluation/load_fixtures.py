"""Load the supplied fixtures into the seeded demo clients of a DEV database and process them
with the real worker code (in-process). For local evaluation and demos only.

    cd backend && uv run python ../evaluation/load_fixtures.py [FIXTURES_DIR] [--reset]

Folder -> client: 01_Juniper_Transit -> Juniper Transit, 02_Meridian_Venue_Works -> Meridian
Venue Works, 03_Cedar_Fulfilment -> Cedar Fulfilment, 04_OCR_And_Recovery -> OCR and Recovery
Lab. --reset deletes those clients' documents first. Refuses to run against a *_test database.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend")]

from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import get_engine  # noqa: E402
from app.documents.ingest import ingest_file  # noqa: E402
from app.jobs.runner import process_one  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
FIXTURES = Path(args[0] if args else os.environ.get("FIXTURES_DIR", ROOT / "UBI_SDE_Dense_Demo_Fixtures"))
CLIENTS = {"01_Juniper_Transit": "Juniper Transit", "02_Meridian_Venue_Works": "Meridian Venue Works",
           "03_Cedar_Fulfilment": "Cedar Fulfilment", "04_OCR_And_Recovery": "OCR and Recovery Lab"}

if get_settings().database_url.rsplit("/", 1)[-1].endswith("_test"):
    sys.exit("refusing to load demo data into a test database")

with get_engine().connect() as conn:
    for folder, client in CLIENTS.items():
        c = conn.execute(text("SELECT id, firm_id FROM clients WHERE name = :n"), {"n": client}).one()
        owner = conn.execute(text("SELECT user_id FROM firm_memberships WHERE firm_id = :f AND role = 'owner' LIMIT 1"),
                             {"f": c.firm_id}).scalar_one()
        if "--reset" in sys.argv:
            conn.execute(text("DELETE FROM documents WHERE client_id = :c"), {"c": c.id})
        conn.commit()
        for path in sorted((FIXTURES / folder).iterdir()):
            r = ingest_file(conn, firm_id=c.firm_id, client_id=c.id, user_id=owner, filename=path.name,
                            data=path.read_bytes())
            print(f"{client:22} {path.name:48} {r.as_dict().get('status')} {r.as_dict().get('duplicate', '')}")

n = 0
while process_one("fixture-loader"):
    n += 1
print(f"processed {n} jobs")
with get_engine().connect() as conn:
    for row in conn.execute(text("SELECT c.name, d.filename, d.status, d.failed_stage, "
                                 "(SELECT count(*) FROM chunks k WHERE k.document_id = d.id) AS chunks "
                                 "FROM documents d JOIN clients c ON c.id = d.client_id ORDER BY 1, 2")):
        print(f"{row.name:22} {row.filename:48} {row.status:8} {row.failed_stage or '':10} chunks={row.chunks}")
