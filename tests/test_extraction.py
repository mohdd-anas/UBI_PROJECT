"""Extraction pipeline on synthetic documents generated in code (no DB, no fixtures).
Deterministic: fixed text and positions, seeded marks, local Tesseract."""

import io

import numpy as np
import pymupdf
import pytest
from PIL import Image

from app.extraction import ocr as ocr_mod
from app.extraction.layout import order_into_rows
from app.extraction.legibility import classify_line, display_text
from app.extraction.model import Line, Word
from app.extraction.pipeline import _finish_page, extract_document
from app.extraction.render import render_page_png
from app.llm.vision import UnavailableVisionProvider, VisionReading
from tests import synthetic as S

PDF, PNG, JPEG = "application/pdf", "image/png", "image/jpeg"


def _valid(b):
    return all(0.0 <= v <= 1.0 for v in b) and b[0] <= b[2] and b[1] <= b[3]


def _ink_inside(png: bytes, bbox) -> float:
    img = Image.open(io.BytesIO(png)).convert("L")
    W, H = img.size
    crop = np.asarray(img.crop((int(bbox[0] * W), int(bbox[1] * H), int(bbox[2] * W) + 1, int(bbox[3] * H) + 1)))
    return float((crop < 128).mean()) if crop.size else 0.0


@pytest.fixture(scope="module")
def invoice_pdf():
    return S.digital_pdf([S.INVOICE_LINES])


@pytest.fixture(scope="module")
def invoice_scan(invoice_pdf):
    return S.render(invoice_pdf, dpi=200)


# ---------------------------------------------------------------- digital PDFs


def test_digital_pdf_uses_text_layer_without_ocr(invoice_pdf, monkeypatch):
    def no_ocr(*a, **k):
        raise AssertionError("clean digital text must not be OCRed")

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_data", no_ocr)
    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_osd", no_ocr)
    page = extract_document(PDF, invoice_pdf).pages[0]
    assert page.method == "text_layer" and page.ocr_confidence is None and page.rotation_applied == 0
    assert page.page_no == 1 and (page.width, page.height) == (595.0, 842.0)
    assert "Invoice number: SYN-7781" in page.transcription
    assert all(l.source == "text_layer" and l.status == "clear" for l in page.lines)
    assert page.flags == [] and page.warnings == []
    words = [w for l in page.lines for w in l.words]
    assert {"Copper", "1,800.00", "3,500.00"} <= {w.text for w in words}


def test_page_numbers_are_one_based_and_in_order():
    pdf = S.digital_pdf([[(72, 100, f"This is page marker {i}")] for i in range(1, 6)])
    result = extract_document(PDF, pdf)
    assert [p.page_no for p in result.pages] == [1, 2, 3, 4, 5]
    for p in result.pages:
        assert f"page marker {p.page_no}" in p.transcription
        assert all(l.id.startswith(f"p{p.page_no}-l") for l in p.lines)
    assert result.summary["pages"] == 5 and result.summary["methods"] == {"text_layer": 5}


def test_reading_order_follows_the_page_not_the_content_stream():
    # Written bottom-up and right-to-left into the PDF; must be read top-down, left-to-right.
    items = [(300, 400, "Fourth: right column, lower"), (72, 400, "Third: left column, lower"),
             (300, 120, "Second: right column, top"), (72, 120, "First: left column, top")]
    page = extract_document(PDF, S.digital_pdf([items])).pages[0]
    text = page.transcription
    order = [text.index(k) for k in ("First", "Second", "Third", "Fourth")]
    assert order == sorted(order)
    assert "First: left column, top\tSecond: right column, top" in text  # same visual row, columns kept


def test_bboxes_are_normalised_and_point_at_the_ink(invoice_pdf):
    page = extract_document(PDF, invoice_pdf).pages[0]
    png = render_page_png(PDF, invoice_pdf, 1, page.rotation_applied, 1200)
    for line in page.lines:
        assert _valid(line.bbox)
        assert all(_valid(w.bbox) for w in line.words)
        assert _ink_inside(png, line.bbox) > 0.02, line.text  # the box really covers the printed text
    total = next(l for l in page.lines if "3,500.00" in l.text)
    assert total.bbox[1] == pytest.approx((280 - 11) / 842, abs=0.02)  # baseline 280pt, ~11pt font


def test_rotated_pdf_page_boxes_match_the_displayed_page():
    pdf = S.digital_pdf([[(72, 100, "Rotated page heading"), (72, 300, "Second line far below")]], rotate=90)
    page = extract_document(PDF, pdf).pages[0]
    assert (page.width, page.height) == (842.0, 595.0)  # displayed landscape
    png = render_page_png(PDF, pdf, 1, 0, 1200)
    for line in page.lines:
        assert _valid(line.bbox) and _ink_inside(png, line.bbox) > 0.02, line.text


# ---------------------------------------------------------------- OCR


def test_scanned_pdf_is_ocred_with_word_confidence(invoice_scan):
    page = extract_document(PDF, S.scanned_pdf([invoice_scan])).pages[0]
    assert page.method == "ocr" and page.ocr_confidence > 85
    assert "Invoice number: SYN-7781" in page.transcription
    assert "Brass fittings set\t4\t275.00\t1,100.00" in page.transcription  # row + column order
    words = [w for l in page.lines for w in l.words]
    assert all(0 <= w.confidence <= 100 and _valid(w.bbox) for w in words)
    assert page.flags == []


@pytest.mark.parametrize("fmt,ctype", [("PNG", PNG), ("JPEG", JPEG)])
def test_png_and_jpeg_ocr(invoice_scan, fmt, ctype):
    page = extract_document(ctype, S.image_bytes(invoice_scan, fmt)).pages[0]
    assert page.method == "ocr" and page.rotation_applied == 0
    assert "Total\t3,500.00" in page.transcription
    assert (page.width, page.height) == invoice_scan.size


@pytest.mark.parametrize("turn,expected", [(90, 90), (-90, 270), (180, 180)])
def test_rotated_photo_is_detected_and_corrected(invoice_scan, turn, expected):
    rotated = invoice_scan.rotate(turn, expand=True)  # PIL: positive = counter-clockwise
    page = extract_document(JPEG, S.image_bytes(rotated, "JPEG")).pages[0]
    assert page.rotation_applied == expected
    assert "ROTATION_CORRECTED" in {w.code for w in page.warnings}
    assert "Invoice number: SYN-7781" in page.transcription
    assert (page.width, page.height) == invoice_scan.size  # reported upright
    png = render_page_png(JPEG, S.image_bytes(rotated, "JPEG"), 1, page.rotation_applied, 1200)
    assert Image.open(io.BytesIO(png)).size[1] > Image.open(io.BytesIO(png)).size[0]  # served upright
    heading = next(l for l in page.lines if "SAMPLE TRADING HOUSE" in l.text)
    assert _ink_inside(png, heading.bbox) > 0.02


def test_orientation_fallback_when_osd_fails(invoice_scan, monkeypatch):
    def broken_osd(*a, **k):
        raise ocr_mod.pytesseract.TesseractError(1, "Too few characters")

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_osd", broken_osd)
    page = extract_document(PNG, S.image_bytes(invoice_scan.rotate(90, expand=True))).pages[0]
    assert page.rotation_applied == 90
    assert "trial" in next(w.message for w in page.warnings if w.code == "ROTATION_CORRECTED")


def test_mixed_page_keeps_text_layer_and_ocrs_only_the_image_region(invoice_scan):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 60), "Digital cover heading", fontsize=12)
    page.insert_text((72, 80), "Typed paragraph that is already selectable", fontsize=10)
    crop = invoice_scan.crop((0, 0, invoice_scan.width, invoice_scan.height // 3))
    page.insert_image(pymupdf.Rect(40, 300, 555, 300 + 515 * crop.height / crop.width),
                      stream=S.image_bytes(crop))
    result = extract_document(PDF, doc.tobytes()).pages[0]
    assert result.method == "mixed"
    sources = {l.source for l in result.lines}
    assert sources == {"text_layer", "ocr"}
    assert "Digital cover heading" in result.transcription and "SYN-7781" in result.transcription
    assert all(l.source == "ocr" for l in result.lines if "SYN-7781" in l.text)
    assert all(l.source == "text_layer" for l in result.lines if "Digital cover" in l.text)
    assert result.transcription.count("Digital cover heading") == 1  # not read twice
    ocr_lines = [l for l in result.lines if l.source == "ocr"]
    assert all(l.bbox[1] >= 300 / 842 - 0.01 for l in ocr_lines)  # OCR boxes land inside the image region
    assert "MIXED_PAGE" in {w.code for w in result.warnings}


# ---------------------------------------------------------------- ambiguity: flag, never guess


@pytest.mark.parametrize("where", ["value", "description", "margin"])
def test_unreadable_marks_are_flagged_not_guessed(invoice_scan, where):
    W, H = invoice_scan.size
    box = {"value": (295, 232, 345, 250), "description": (70, 208, 200, 226), "margin": (380, 400, 520, 440)}[where]
    box = (int(box[0] / 595 * W), int(box[1] / 842 * H), int(box[2] / 595 * W), int(box[3] / 842 * H))
    page = extract_document(PNG, S.image_bytes(S.scribble(invoice_scan, box, seed=7, strokes=12))).pages[0]
    assert page.flags, "an unreadable mark must be flagged"
    norm = (box[0] / W, box[1] / H, box[2] / W, box[3] / H)
    assert any(f.bbox[0] <= norm[2] and f.bbox[2] >= norm[0] and f.bbox[1] <= norm[3] and f.bbox[3] >= norm[1]
               for f in page.flags), "a flag must point at the marked region"
    assert all(f.status in {"uncertain", "illegible", "needs_review"} for f in page.flags)
    # Without an external vision provider the page still completes, with an explicit warning.
    assert "FLAGGED_REGIONS" in {w.code for w in page.warnings}


def test_illegible_text_is_not_transcribed_and_uncertain_is_marked():
    def w(t, c, x):  # word box 0.01 per character, so 0.01 gaps read as normal spaces
        return Word(t, (x, 0.1, x + 0.01 * len(t), 0.12), c)

    line = Line("Qty 41 EA", (0.1, 0.1, 0.4, 0.12), "ocr", [w("Qty", 95, 0.1), w("41", 62, 0.14), w("EA", 91, 0.17)])
    line.status = classify_line(line)
    assert line.status == "needs_review"  # an uncertain value with digits
    assert display_text(line) == "Qty [?41] EA"

    scrawl = Line("gesciew Sesh", (0.1, 0.2, 0.4, 0.22), "ocr", [w("gesciew", 0, 0.1), w("Sesh", 27, 0.2)])
    scrawl.status = classify_line(scrawl)
    assert scrawl.status == "illegible" and display_text(scrawl) == "[illegible]"

    word_note = Line("Recheck frieght", (0.1, 0.3, 0.4, 0.32), "ocr", [w("Recheck", 93, 0.1), w("frieght", 65, 0.18)])
    word_note.status = classify_line(word_note)
    assert word_note.status == "uncertain" and display_text(word_note) == "Recheck [?frieght]"

    separators = Line("A / B", (0.1, 0.4, 0.4, 0.42), "ocr", [w("A", 96, 0.1), w("/", 55, 0.15), w("B", 96, 0.2)])
    assert classify_line(separators) == "clear"  # punctuation has no content to misread


# ---------------------------------------------------------------- optional vision second opinion


class StubVision:
    available = True
    name = "stub"

    def __init__(self, reply=None, raises=False):
        self.reply, self.raises, self.calls = reply, raises, 0

    def read_region(self, png, ocr_text):
        self.calls += 1
        assert png.startswith(b"\x89PNG")
        if self.raises:
            raise TimeoutError("provider timed out")
        return self.reply(ocr_text) if self.reply else None


def _flagged_line():
    words = [Word("Recheck", (0.1, 0.1, 0.2, 0.12), 93.0), Word("freight", (0.21, 0.1, 0.3, 0.12), 60.0)]
    return Line("Recheck freight", (0.1, 0.1, 0.3, 0.12), "ocr", words, 76.0)


def _finish(vision):
    img = Image.new("L", (400, 400), 255)
    return _finish_page(1, 400, 400, 0, "ocr", [_flagged_line()], [], [], vision, img)


def test_vision_agreement_clears_a_region():
    page = _finish(StubVision(lambda t: VisionReading(t, "clear", "stub-model")))
    assert page.lines[0].status == "clear" and page.flags == []
    assert page.lines[0].alternatives[0]["disagrees"] is False


def test_vision_disagreement_is_flagged_with_both_readings():
    page = _finish(StubVision(lambda t: VisionReading("Recheck weight", "clear", "stub-model")))
    line = page.lines[0]
    assert line.status == "needs_review" and page.flags[0].reason == "OCR and vision readings differ"
    assert "Recheck freight" in line.display and "Recheck weight" in line.display
    assert line.text == "Recheck freight"  # OCR raw is never overwritten


def test_vision_can_declare_illegible():
    page = _finish(StubVision(lambda t: VisionReading("", "illegible", "stub-model")))
    assert page.lines[0].status == "illegible" and page.transcription == "[illegible]"


def test_vision_failure_degrades_gracefully():
    vision = StubVision(raises=True)
    page = _finish(vision)
    assert vision.calls == 1
    assert page.lines[0].status == "uncertain" and len(page.flags) == 1
    assert "VISION_ERROR" in {w.code for w in page.warnings}


def test_no_vision_provider_keeps_flags_and_says_so():
    page = _finish(UnavailableVisionProvider("none", "not configured"))
    assert page.lines[0].status == "uncertain" and page.transcription == "Recheck [?freight]"
    assert "VISION_UNAVAILABLE" in {w.code for w in page.warnings}


def test_vision_reading_of_an_unread_mark_stays_under_review(invoice_scan):
    """OCR found no text in a mark; vision 'reads' it. That is never accepted as clear."""
    W, H = invoice_scan.size
    box = (int(380 / 595 * W), int(400 / 842 * H), int(520 / 595 * W), int(440 / 842 * H))
    vision = StubVision(lambda t: VisionReading("approved", "clear", "stub-model"))
    page = extract_document(PNG, S.image_bytes(S.scribble(invoice_scan, box, seed=7, strokes=12)), vision=vision).pages[0]
    mark = next(f for f in page.flags if not f.line_id)
    assert mark.status == "needs_review" and mark.alternatives[0]["text"] == "approved"
    assert "approved" not in page.transcription  # vision-only readings are not transcribed
    assert "VISION_UNAVAILABLE" not in {w.code for w in page.warnings}


def test_vision_calls_are_capped_per_page(settings_override):
    settings_override(vision_max_regions_per_page=2)
    vision = StubVision(lambda t: VisionReading(t, "uncertain", "stub-model"))
    lines = []
    for i in range(5):
        y = 0.1 + i * 0.05
        lines.append(Line("x 41", (0.1, y, 0.3, y + 0.02), "ocr",
                          [Word("x", (0.1, y, 0.12, y + 0.02), 95.0), Word("41", (0.2, y, 0.3, y + 0.02), 55.0)], 70.0))
    page = _finish_page(1, 400, 400, 0, "ocr", lines, [], [], vision, Image.new("L", (400, 400), 255))
    assert vision.calls == 2 and "VISION_CAP_REACHED" in {w.code for w in page.warnings}


# ---------------------------------------------------------------- tables


def test_ruled_table_structure_continuation_and_summary_rows():
    header = ["Code", "Description", "Qty", "Unit price", "Amount"]
    p1 = [[f"A-{i}", f"Widget type {i}", str(i), "10.00", f"{10 * i}.00"] for i in range(1, 6)]
    p2 = [[f"A-{i}", f"Widget type {i}", str(i), "10.00", f"{10 * i}.00"] for i in range(6, 9)]
    footer = [["", "Subtotal", "", "", "360.00"], ["", "GST 18%", "", "", "64.80"], ["Total", "", "", "", "424.80"]]
    pdf = S.ruled_table_pdf(header, [p1, p2], footer_rows=footer, title="Synthetic ledger")
    pages = extract_document(PDF, pdf).pages
    t1, t2 = pages[0].tables[0], pages[1].tables[0]
    assert t1.header == header and t1.n_cols == 5
    assert [r.kind for r in t1.rows] == ["header"] + ["item"] * 5
    assert [c.text for c in t1.rows[3].cells] == ["A-3", "Widget type 3", "3", "10.00", "30.00"]
    assert all(c.bbox and _valid(c.bbox) for r in t1.rows for c in r.cells)
    # Page 2 repeats the header: it is linked as a continuation, not a new table.
    assert t2.continued_from == t1.id and t1.continues_on == t2.id
    kinds = [r.kind for r in t2.rows]
    assert kinds == ["header", "item", "item", "item", "summary", "summary", "summary"]
    assert "[table p2-t1, continues p1-t1]" in pages[1].transcription
    assert "| A-7 | Widget type 7 | 7 | 10.00 | 70.00 |" in pages[1].transcription
    assert "| Total |  |  |  | 424.80 |  (summary)" in pages[1].transcription


def test_long_landscape_register_keeps_every_row():
    header = ["#", "Section", "Counterparty", "Doc no.", "Taxable", "Tax", "Gross"]
    rows = [[str(i), "B2B" if i % 3 else "CREDIT", f"Party {i % 7}", f"D-{1000 + i}", f"{i * 10}.00",
             f"{i * 1.8:.2f}", f"{i * 11.8:.2f}"] for i in range(1, 61)]
    pdf = S.ruled_table_pdf(header, [rows[i:i + 20] for i in range(0, 60, 20)], landscape=True)
    pages = extract_document(PDF, pdf).pages
    items = [r for p in pages for t in p.tables for r in t.rows if r.kind == "item"]
    assert len(items) == 60
    assert [r.cells[0].text for r in items] == [str(i) for i in range(1, 61)]
    assert [p.tables[0].continued_from for p in pages] == [None, "p1-t1", "p2-t1"]


# ---------------------------------------------------------------- unfamiliar layout


def test_unfamiliar_credit_memo_layout():
    """Landscape, right-aligned header, EUR, amount-first borderless grid, two pages:
    nothing like the supplied fixtures."""
    result = extract_document(PDF, S.unfamiliar_invoice_pdf())
    p1, p2 = result.pages
    assert (p1.width, p1.height) == (842.0, 595.0) and p1.method == "text_layer"
    assert "Fjordline Optics GmbH\tCREDIT MEMO CM/2026/0042" in p1.transcription
    assert "Credit total EUR 186.00" in p1.transcription
    for row in ("37.50", "R-102", "Tripod quick plate"):
        assert row in p1.transcription
    # Columns stay in their order on each row: amount, ref, article, units, each, VAT.
    (row,) = [l for l in p1.transcription.splitlines() if "R-103" in l]
    cells = [c.strip() for c in row.replace("|", "\t").split("\t") if c.strip()]
    assert cells == ["49.50", "R-103", "Tripod quick plate", "5", "9.90", "19%"]
    assert "Credit applies to order PO-55-REF only." in p2.transcription
    assert p2.page_no == 2


# ---------------------------------------------------------------- worker integration helpers


def test_extraction_reports_progress_for_lease_renewal():
    beats = []
    extract_document(PDF, S.digital_pdf([[(72, 100, f"p{i}")] for i in range(4)]), heartbeat=lambda: beats.append(1))
    assert len(beats) >= 4  # at least once per page


def test_lost_lease_stops_extraction_instead_of_being_retried():
    from types import SimpleNamespace

    from app.jobs.errors import LeaseLost
    from app.jobs.stages import StageContext, extract_compute

    def lost():
        raise LeaseLost("reclaimed by another worker")

    doc = SimpleNamespace(content_type=PDF)
    with pytest.raises(LeaseLost):
        extract_compute(doc, S.digital_pdf([[(72, 100, "x")]]), StageContext(heartbeat=lost))


def test_rendering_failure_is_a_transient_extraction_error(monkeypatch):
    from types import SimpleNamespace

    from app.extraction import pipeline
    from app.jobs.errors import TransientError
    from app.jobs.stages import extract_compute

    def boom(*a, **k):
        raise RuntimeError("tesseract binary missing")

    monkeypatch.setattr(pipeline, "extract_pdf_page", boom)
    with pytest.raises(TransientError) as e:
        extract_compute(SimpleNamespace(content_type=PDF), S.digital_pdf([[(72, 100, "x")]]))
    assert e.value.code == "EXTRACTION_ERROR"


def test_reading_order_groups_slightly_skewed_scan_rows():
    slope, h = 0.015, 0.009  # ~0.9 degree skew; text height (normalised)

    def line(text, base, x0, x1, n=4):
        """Words along the skewed baseline y = base + slope * x."""
        step = (x1 - x0) / n
        words = []
        for i in range(n):
            wx0, wx1 = x0 + i * step, x0 + (i + 1) * step - 0.01
            y = base + slope * (wx0 + wx1) / 2
            words.append(Word(f"{text}{i}", (wx0, y, wx1, y + h), 95.0))
        return Line(text, (x0, min(w.bbox[1] for w in words), x1, max(w.bbox[3] for w in words)), "ocr", words, 95.0)

    # Left and right halves of each row are separate OCR lines (as Tesseract returns them).
    # On the skewed scan the right half sits lower than the left half: same row anyway.
    lines = []
    for r in range(6):
        base = 0.2 + r * 0.025
        lines.append(line(f"L{r}", base, 0.05, 0.35))
        lines.append(line(f"R{r}", base, 0.5, 0.95))
    assert order_into_rows(lines[:0]) == []
    rows = order_into_rows(lines)
    assert [[l.text for l in row] for row in rows] == [[f"L{r}", f"R{r}"] for r in range(6)]
