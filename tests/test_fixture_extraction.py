"""Extraction on the supplied UBI demo fixtures (skipped when they are not present locally;
they are not committed). Expected fixture values live ONLY here, never in app code."""

import os
from functools import cache
from pathlib import Path

import pytest

from app.extraction.pipeline import extract_document

FIXTURES = Path(os.environ.get("FIXTURES_DIR", Path(__file__).resolve().parents[1] / "UBI_SDE_Dense_Demo_Fixtures"))
pytestmark = pytest.mark.skipif(not FIXTURES.is_dir(), reason="supplied fixtures not present (set FIXTURES_DIR)")

TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg"}


@cache
def extract(relpath: str):
    path = FIXTURES / relpath
    return extract_document(TYPES[path.suffix], path.read_bytes())


def text_of(result):
    return "\n".join(p.transcription for p in result.pages)


def test_selectable_invoice_text_and_table():
    r = extract("01_Juniper_Transit/01_steel_tax_invoice.pdf")
    assert [p.method for p in r.pages] == ["text_layer", "text_layer"]
    p1 = r.pages[0]
    assert "Legal name: Northforge Steelworks" in p1.transcription
    t = p1.tables[0]
    assert t.header == ["SKU", "Description of goods", "HSN", "Qty/UOM", "Rate INR", "GST", "Taxable INR"]
    assert sum(row.kind == "item" for row in t.rows) == 16
    assert "| NST-001 | Mild-steel flats 40 x 5 mm / lot 07 | 7211 | 45 KG | 94.00 | 18% | 4,230.00 |" in p1.transcription


def test_multi_page_invoice_keeps_page_order_and_links_the_table():
    r = extract("01_Juniper_Transit/01_steel_tax_invoice.pdf")
    p1, p2 = r.pages
    assert "NST-016" in p1.transcription and "NST-016" not in p2.transcription
    assert "NST-017" in p2.transcription and "NST-030" in p2.transcription
    assert p2.tables[0].continued_from == "p1-t1"
    summary = p2.tables[1]
    kinds = {row.cells[0].text: row.kind for row in summary.rows}
    assert kinds["Amount due as printed"] == "summary" and kinds["Net taxable value"] == "summary"


def test_scanned_timber_invoice_is_ocred_and_handwriting_is_flagged():
    r = extract("01_Juniper_Transit/02_timber_handwritten_scan.pdf")
    assert [p.method for p in r.pages] == ["ocr", "ocr"]
    assert all(p.ocr_confidence > 85 for p in r.pages)
    text = text_of(r)
    for printed in ("Document no.: CT-205", "Net taxable value\t232,036.00", "IGST on taxable rows\t41,766.48",
                    "Amount due as printed\t273,877.48", "CT-024"):
        assert printed in text
    # Rows keep their columns in order on one line.
    assert any(l.startswith("CT-019\tTimber brace tapered / lot 25\t4421\t37 EA\t192.00\t18%\t7,104.00")
               for l in text.splitlines())
    statuses = {f.status for p in r.pages for f in p.flags}
    assert "needs_review" in statuses  # handwritten quantity corrections are not trusted
    assert all("VISION_UNAVAILABLE" in {w.code for w in p.warnings} for p in r.pages if p.flags)


def test_scanned_manufacturer_registration():
    r = extract("02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf")
    (p,) = r.pages
    assert p.method == "ocr"
    for printed in ("Legal name: Arcbeam Rolling Works", "Trade name: Arcbeam Industrial Steel",
                    "Training registry number: DEMO-REG-ARW-0105"):
        assert printed in p.transcription
    assert p.flags  # the handwritten remark and low-contrast footer are flagged, not presented as certain


def test_173_row_landscape_register():
    r = extract("02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf")
    assert len(r.pages) == 7 and all(p.method == "text_layer" for p in r.pages)
    assert all((p.width, p.height) == (841.89, 595.28) for p in r.pages)
    tables = [t for p in r.pages for t in p.tables]
    assert len(tables) == 7 and all(t.n_cols == 12 for t in tables)
    items = [row for t in tables for row in t.rows if row.kind == "item"]
    assert len(items) == 173
    assert [row.cells[0].text for row in items] == [str(i) for i in range(1, 174)]
    sections = {row.cells[1].text for row in items}
    assert sections == {"B2B", "CREDIT", "AMEND", "B2C"}
    assert [t.continued_from for t in tables] == [None] + [f"p{i}-t1" for i in range(1, 7)]


def test_24_page_agreement():
    r = extract("03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf")
    assert len(r.pages) == 24 and [p.page_no for p in r.pages] == list(range(1, 25))
    assert all(p.method == "text_layer" and len(p.transcription) > 1500 for p in r.pages)
    flat = [" ".join(p.transcription.split()) for p in r.pages]  # prose wraps across lines
    assert "remedy request must be received within 14 calendar days" in flat[12]  # buried clause, page 13
    assert "13.2 Operative requirement" in r.pages[12].transcription
    assert not any("within 14 calendar days" in f for i, f in enumerate(flat) if i != 12)


def test_mixed_digital_and_handwritten_packet():
    r = extract("03_Cedar_Fulfilment/03_mixed_packet_handwritten_receiving_log.pdf")
    cover, log = r.pages
    assert cover.method == "text_layer" and cover.tables and cover.flags == []
    assert log.method == "ocr"
    assert log.quality == "low" and "LOW_OCR_QUALITY" in {w.code for w in log.warnings}
    assert {"illegible", "uncertain"} <= {f.status for f in log.flags}
    assert "Receiving desk: manual record" in log.transcription


def test_png_scanned_invoice():
    (p,) = extract("04_OCR_And_Recovery/03_scanned_invoice.png").pages
    assert p.method == "ocr" and p.rotation_applied == 0
    for printed in ("INVOICE QP-2026-031", "Receipt rolls\t12\t180.00\t2,160.00", "Printed total: 3,250.00"):
        assert printed in p.transcription
    assert p.flags  # the handwritten note


def test_rotated_jpeg_is_corrected_and_matches_the_upright_scan():
    (rot,) = extract("04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg").pages
    (up,) = extract("04_OCR_And_Recovery/timber_invoice_handwritten_page.png").pages
    assert rot.rotation_applied == 90 and up.rotation_applied == 0
    assert (rot.width, rot.height) == (up.width, up.height)
    key = ["Document no.: CT-205", "CT-016\tHardwood pallet runner / lot 22\t4407\t22 EA\t293.00\t18%\t6,446.00"]
    assert all(k in rot.transcription and k in up.transcription for k in key)
    shared = set(rot.transcription.splitlines()) & set(up.transcription.splitlines())
    assert len(shared) >= 0.8 * len(up.transcription.splitlines())


def test_corrupted_pdf_cannot_be_opened():
    from types import SimpleNamespace

    from app.jobs.errors import PermanentError
    from app.jobs.stages import inspect_compute

    data = (FIXTURES / "04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf").read_bytes()
    with pytest.raises(PermanentError) as e:
        inspect_compute(SimpleNamespace(content_type="application/pdf"), data)
    assert e.value.code == "UNREADABLE_FILE"
