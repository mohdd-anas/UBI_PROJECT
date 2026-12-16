"""Measure extraction time for representative inputs (for HLD capacity assumptions).

    cd backend && uv run python ../evaluation/extraction_timings.py [FIXTURES_DIR]

Uses the supplied fixtures when available plus one synthetic unfamiliar document.
Prints one row per document: pages, methods, total and per-page milliseconds.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from app.extraction.pipeline import extract_document  # noqa: E402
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
    print(f"| {label} | {len(r.pages)} | {methods} | {ms:,.0f} | {ms / len(r.pages):,.0f} | {r.summary['flagged_regions']} |")


print(f"cpus visible: {os.cpu_count()}  (OMP_THREAD_LIMIT={os.environ.get('OMP_THREAD_LIMIT', 'unset')})")
print("| document | pages | methods | total ms | ms/page | flagged regions |")
print("|---|---|---|---|---|---|")
for label, rel in CASES:
    path = FIXTURES / rel
    if path.exists():
        run(label, TYPES[path.suffix], path.read_bytes())
run("synthetic unfamiliar credit memo (2 pages)", "application/pdf", synthetic.unfamiliar_invoice_pdf())
