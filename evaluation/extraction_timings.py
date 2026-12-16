"""Measure extraction (Phase 3) and structuring (Phase 4) time separately for
representative inputs (for HLD capacity assumptions).

    cd backend && uv run python ../evaluation/extraction_timings.py [FIXTURES_DIR]

Uses the supplied fixtures when available plus one synthetic unfamiliar document.
Prints one row per document: pages, methods, extraction ms (total and per page), and the
additional structuring ms (classification, fields, items, reconciliation; no OCR). Structuring
runs on the stored layout after the same JSON round-trip the database applies.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

import json  # noqa: E402

from app.extraction.pipeline import extract_document  # noqa: E402
from app.structuring.structure import structure_document  # noqa: E402
from tests import synthetic  # noqa: E402

FIXTURES = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("FIXTURES_DIR", ROOT / "UBI_SDE_Dense_Demo_Fixtures"))
CASES = [
    ("clean digital invoice (2 pages)", "01_Juniper_Transit/01_steel_tax_invoice.pdf"),
    ("173-row register (7 landscape pages)", "02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf"),
    ("long agreement (24 pages)", "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"),
    ("scanned PDF (2 pages, handwriting)", "01_Juniper_Transit/02_timber_handwritten_scan.pdf"),
    ("scanned PNG (1 page)", "04_OCR_And_Recovery/03_scanned_invoice.png"),
    ("rotated JPEG (1 page)", "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"),
    ("mixed packet (digital + handwritten)", "03_Cedar_Fulfilment/03_mixed_packet_handwritten_receiving_log.pdf"),
]
TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg"}


def run(label, content_type, data):
    t = time.perf_counter()
    r = extract_document(content_type, data)
    ms = (time.perf_counter() - t) * 1000
    methods = ",".join(f"{k}:{v}" for k, v in r.summary["methods"].items())
    rows = [{"page_no": p.page_no, "method": p.method, "width": p.width, "height": p.height,
             "layout": json.loads(json.dumps({**p.layout_json(), "quality": p.quality}, default=float))} for p in r.pages]
    t = time.perf_counter()
    doc = structure_document(rows)
    sms = (time.perf_counter() - t) * 1000
    print(f"| {label} | {len(r.pages)} | {methods} | {ms:,.0f} | {ms / len(r.pages):,.0f} | {r.summary['flagged_regions']} "
          f"| {doc.document_type} | {len(doc.line_items)} | {sms:,.1f} |")


print(f"cpus visible: {os.cpu_count()}  (OMP_THREAD_LIMIT={os.environ.get('OMP_THREAD_LIMIT', 'unset')})")
print("| document | pages | methods | extract ms | extract ms/page | flagged regions | type | items | structure ms |")
print("|---|---|---|---|---|---|---|---|---|")
for label, rel in CASES:
    path = FIXTURES / rel
    if path.exists():
        run(label, TYPES[path.suffix], path.read_bytes())
run("synthetic unfamiliar credit memo (2 pages)", "application/pdf", synthetic.unfamiliar_invoice_pdf())
