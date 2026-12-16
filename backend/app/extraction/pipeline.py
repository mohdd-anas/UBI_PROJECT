"""Adaptive page extraction. Each page is routed on what it actually contains:

  text_layer  selectable text, no large image regions  -> PyMuPDF words/lines/tables, no OCR
  mixed       selectable text + large image regions    -> text layer, plus OCR of each image
              that carries no selectable text (stamps, pasted scans, handwritten notes)
  ocr         no usable text layer (scanned PDF page, PNG, JPEG)
              -> orientation check, preprocessing, Tesseract words with confidence

OCR lines are labelled clear / uncertain / illegible / needs_review (see legibility.py).
Uncertain regions may be sent to an external vision provider for a second reading when
one is configured; its answer never silently replaces OCR (a disagreement is flagged).
No step here knows anything about particular vendors, layouts or fixture files.
"""

import io
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image

from app.config import get_settings
from app.extraction import ink, ocr
from app.extraction.layout import inside, make_line, norm_box, order_into_rows, render_transcription
from app.extraction.legibility import classify_line, display_text
from app.extraction.model import Flag, Line, PageExtraction, PageWarning, Word
from app.extraction.tables import extract_tables, link_continued_tables
from app.llm.vision import UnavailableVisionProvider, VisionProvider

EXTRACTOR_VERSION = "extract/1"


@dataclass
class DocumentExtraction:
    pages: list[PageExtraction]
    summary: dict


def _noop() -> None:
    return None


def extract_document(
    content_type: str, data: bytes, *, vision: VisionProvider | None = None,
    heartbeat: Callable[[], None] = _noop,
) -> DocumentExtraction:
    vision = vision or UnavailableVisionProvider("none", "not provided")
    started = time.monotonic()
    if content_type == "application/pdf":
        import pymupdf

        pages = []
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            for i, page in enumerate(pdf, start=1):
                heartbeat()
                pages.append(_timed(lambda p=page, n=i: extract_pdf_page(p, n, vision, heartbeat)))
    else:
        heartbeat()
        pages = [_timed(lambda: extract_image(ocr.open_image(data), 1, vision, heartbeat))]
    link_continued_tables(pages)
    for p in pages:  # transcriptions were rendered per page; add the cross-page links now
        for t in p.tables:
            if t.continued_from:
                p.transcription = p.transcription.replace(f"[table {t.id}]", f"[table {t.id}, continues {t.continued_from}]")

    methods = Counter(p.method for p in pages)
    summary = {
        "extractor_version": EXTRACTOR_VERSION,
        "pages": len(pages),
        "methods": dict(methods),
        "tables": sum(len(p.tables) for p in pages),
        "flagged_regions": sum(len(p.flags) for p in pages),
        "flag_status": dict(Counter(f.status for p in pages for f in p.flags)),
        "rotation_corrected_pages": [p.page_no for p in pages if p.rotation_applied],
        "low_quality_pages": [p.page_no for p in pages if p.quality == "low"],
        "vision": {"provider": vision.name, "available": vision.available},
        "warnings": sorted({w.code for p in pages for w in p.warnings}),
        "extract_ms": round((time.monotonic() - started) * 1000),
    }
    return DocumentExtraction(pages, summary)


def _timed(fn) -> PageExtraction:
    t = time.monotonic()
    page = fn()
    page.extract_ms = round((time.monotonic() - t) * 1000)
    return page


# ------------------------------------------------------------------ PDF pages


def _text_layer_unreliable(text: str) -> bool:
    """Broken font encodings show up as replacement/control characters."""
    if not text:
        return False
    bad = sum(ch == "�" or (ord(ch) < 32 and ch not in "\n\t\r") for ch in text)
    return bad / len(text) > 0.1


def extract_pdf_page(page, page_no: int, vision: VisionProvider, heartbeat) -> PageExtraction:
    import pymupdf

    s = get_settings()
    width, height = page.rect.width, page.rect.height  # displayed (rotation-aware) size
    transform = page.rotation_matrix
    raw_text = page.get_text()
    warnings: list[PageWarning] = []

    unreliable = _text_layer_unreliable(raw_text)
    if unreliable:
        warnings.append(PageWarning("TEXT_LAYER_UNRELIABLE", "selectable text looks corrupted; page was OCRed"))
    if len(raw_text.strip()) < s.text_layer_min_chars or unreliable:
        heartbeat()
        img = _render_gray(page, s.ocr_dpi)
        return extract_image(img, page_no, vision, heartbeat, warnings=warnings, page_units=(width, height))

    # Text layer: words grouped by PyMuPDF's (block, line), mapped to the displayed page.
    groups: dict[tuple[int, int], list[Word]] = {}
    for x0, y0, x1, y1, text, block, line_no, _ in page.get_text("words"):
        r = pymupdf.Rect(x0, y0, x1, y1) * transform
        groups.setdefault((block, line_no), []).append(Word(text, norm_box(r.x0, r.y0, r.x1, r.y1, width, height)))
    lines = [make_line(words, "text_layer") for words in groups.values()]
    tables = extract_tables(page, page_no, transform, width, height)

    # Image regions that carry no selectable text are OCRed (mixed page).
    regions = []
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) * transform & page.rect
        if r.is_empty or (r.width * r.height) / (width * height) < s.mixed_min_image_fraction:
            continue
        box = norm_box(r.x0, r.y0, r.x1, r.y1, width, height)
        text_inside = sum(len(w.text) for l in lines for w in l.words if inside(w.bbox, box))
        if text_inside < s.text_layer_min_chars:
            regions.append(box)

    method = "text_layer"
    ocr_image = None
    if regions:
        method = "mixed"
        heartbeat()
        ocr_image = _render_gray(page, s.ocr_dpi)
        W, H = ocr_image.size
        for box in regions:
            crop_box = (int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H))
            crop = ocr_image.crop(crop_box)
            lines += ocr.ocr_lines(crop, offset=crop_box[:2], full_size=(W, H))
        warnings.append(PageWarning("MIXED_PAGE", f"{len(regions)} image region(s) without selectable text were OCRed"))

    return _finish_page(page_no, width, height, 0, method, lines, tables, warnings, vision, ocr_image)


def _render_gray(page, dpi: int) -> Image.Image:
    import pymupdf

    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


# ------------------------------------------------------------------ images / scanned pages


def extract_image(img: Image.Image, page_no: int, vision: VisionProvider, heartbeat, *,
                  warnings: list[PageWarning] | None = None, page_units=None) -> PageExtraction:
    warnings = list(warnings or [])
    prepared = ocr.prepare(img)
    rotation, how = ocr.detect_rotation(prepared)
    if rotation:
        prepared = ocr.upright(prepared, rotation)
        warnings.append(PageWarning("ROTATION_CORRECTED", f"page rotated {rotation}° clockwise before OCR ({how})"))
    elif how == "trial":
        warnings.append(PageWarning("ORIENTATION_UNCERTAIN", "orientation detector was unsure; kept the best-reading orientation"))
    heartbeat()
    lines = ocr.ocr_lines(prepared)

    # Page size in the units of the served image: PDF points (OCR page of a PDF) or pixels.
    if page_units:
        w, h = page_units
    else:
        w, h = float(img.width), float(img.height)
    if rotation in (90, 270):
        w, h = h, w
    return _finish_page(page_no, w, h, rotation, "ocr", lines, [], warnings, vision, prepared)


# ------------------------------------------------------------------ shared finishing


def _finish_page(page_no, width, height, rotation, method, lines: list[Line], tables, warnings,
                 vision: VisionProvider, ocr_image: Image.Image | None) -> PageExtraction:
    s = get_settings()
    for line in lines:
        line.status = classify_line(line) if line.source == "ocr" else "clear"

    budget = [s.vision_max_regions_per_page if (vision.available and ocr_image is not None) else 0]

    def take_vision_call() -> bool:
        if budget[0] <= 0:
            if vision.available and ocr_image is not None and not any(w.code == "VISION_CAP_REACHED" for w in warnings):
                warnings.append(PageWarning("VISION_CAP_REACHED", "remaining flagged regions were not sent to vision"))
            return False
        budget[0] -= 1
        return True

    for line in [l for l in lines if l.status != "clear"]:
        if take_vision_call():
            _second_opinion(line, vision, ocr_image, warnings)

    for line in lines:
        if not line.display:
            line.display = display_text(line) if line.source == "ocr" else line.text
        for t in tables:
            if inside(line.bbox, t.bbox):
                line.table_id = t.id
                break

    rows = order_into_rows(lines)
    ordered = [l for row in rows for l in row]
    for i, line in enumerate(ordered, start=1):
        line.id = f"p{page_no}-l{i}"

    flags = [
        Flag(id=f"p{page_no}-f{k}", line_id=l.id, bbox=l.bbox, status=l.status, reason=_reason(l),
             raw_text=l.text, confidence=l.confidence)
        for k, l in enumerate((l for l in ordered if l.status != "clear"), start=1)
    ]
    if method == "ocr" and ocr_image is not None:
        boxes = [w.bbox for l in ordered for w in l.words]
        for box in ink.unread_ink_regions(ocr_image, boxes):
            flag = Flag(id=f"p{page_no}-f{len(flags) + 1}", line_id="", bbox=box, status="illegible",
                        reason="ink that OCR could not read as text (handwriting, stamp or strike-out)",
                        raw_text="", confidence=None)
            if take_vision_call():
                _vision_on_unread_mark(flag, vision, ocr_image, warnings)
            flags.append(flag)
        flags.sort(key=lambda f: (f.bbox[1], f.bbox[0]))
    if flags and not vision.available:
        warnings.append(PageWarning(
            "VISION_UNAVAILABLE",
            f"{len(flags)} region(s) flagged for human review; no external vision reading was made",
        ))
    ocr_words = [w for l in ordered if l.source == "ocr" for w in l.words]
    ocr_conf = None
    if ocr_words:
        n = sum(len(w.text) for w in ocr_words)
        ocr_conf = round(sum(w.confidence * len(w.text) for w in ocr_words) / n, 1)
    # Page-level guard: handwriting is sometimes misread with HIGH word confidence, which no
    # line-level rule can catch. A page whose OCR is weak overall is marked low quality.
    quality = "good"
    ocr_lines = [l for l in ordered if l.source == "ocr"]
    if ocr_lines:
        flagged_share = sum(l.status != "clear" for l in ocr_lines) / len(ocr_lines)
        if (ocr_conf is not None and ocr_conf < s.ocr_page_min_mean_confidence) or (
            flagged_share >= s.ocr_page_max_flagged_fraction
        ):
            quality = "low"
            warnings.append(PageWarning(
                "LOW_OCR_QUALITY",
                f"OCR quality is low on this page (mean confidence {ocr_conf}, {flagged_share:.0%} of lines "
                "flagged); likely handwriting: treat all text on this page as unverified",
            ))
    if not ordered and not tables:
        warnings.append(PageWarning("NO_TEXT_FOUND", "no text could be read on this page"))
    if flags:
        warnings.insert(0, PageWarning("FLAGGED_REGIONS", f"{len(flags)} region(s) need review: "
                                       + ", ".join(f"{v} {k}" for k, v in Counter(f.status for f in flags).items())))

    return PageExtraction(
        page_no=page_no, width=round(width, 2), height=round(height, 2), rotation_applied=rotation, method=method,
        lines=ordered, tables=tables, flags=flags, warnings=warnings, ocr_confidence=ocr_conf,
        transcription=render_transcription(rows, tables), quality=quality,
    )


def _reason(line: Line) -> str:
    if any(a.get("disagrees") for a in line.alternatives):
        return "OCR and vision readings differ"
    return {
        "illegible": "too little OCR confidence to read; not transcribed",
        "needs_review": "uncertain characters in a value with digits (amount, date, ID or quantity)",
        "uncertain": "low OCR confidence",
    }.get(line.status, "")


def _norm(t: str) -> str:
    return "".join(ch.lower() for ch in t if ch.isalnum())


def _ask_vision(vision: VisionProvider, img: Image.Image, bbox, ocr_text: str, warnings: list[PageWarning]):
    W, H = img.size
    pad = 0.01
    box = (max(0, int((bbox[0] - pad) * W)), max(0, int((bbox[1] - pad) * H)),
           min(W, int((bbox[2] + pad) * W)), min(H, int((bbox[3] + pad) * H)))
    buf = io.BytesIO()
    img.crop(box).save(buf, format="PNG")
    try:
        return vision.read_region(buf.getvalue(), ocr_text)
    except Exception as exc:  # an external failure must never fail the document
        warnings.append(PageWarning("VISION_ERROR", f"vision reading failed: {type(exc).__name__}"))
        return None


def _vision_on_unread_mark(flag: Flag, vision: VisionProvider, img: Image.Image, warnings) -> None:
    """OCR saw nothing here, so a vision reading can never make it 'clear' on its own:
    a readable answer becomes needs_review with the reading attached."""
    reading = _ask_vision(vision, img, flag.bbox, "", warnings)
    if reading is None:
        return
    flag.alternatives.append({"source": "vision", "model": reading.model, "text": reading.text,
                              "legibility": reading.legibility})
    if reading.legibility != "illegible" and reading.text.strip():
        flag.status = "needs_review"
        flag.reason = "read only by vision (OCR found no text); confirm against the image"


def _second_opinion(line: Line, vision: VisionProvider, img: Image.Image, warnings: list[PageWarning]) -> None:
    reading = _ask_vision(vision, img, line.bbox, line.text, warnings)
    if reading is None:
        return
    agrees = _norm(reading.text) == _norm(line.text)
    line.alternatives.append({"source": "vision", "model": reading.model, "text": reading.text,
                              "legibility": reading.legibility, "disagrees": not agrees})
    if reading.legibility == "illegible":
        line.status = "illegible"
    elif not agrees:
        line.status = "needs_review"
        line.display = f"[review: ocr \"{line.text}\" / vision \"{reading.text}\"]"
    elif reading.legibility == "clear":
        line.status = "clear"  # two independent readers agree
        line.display = line.text
