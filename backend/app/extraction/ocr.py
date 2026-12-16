"""Tesseract OCR: orientation, preprocessing, words with confidence and boxes, lines.

Rotation convention: `rotation` is the number of degrees the image is turned CLOCKWISE to
make the text upright (Tesseract OSD's "Rotate" value). The page image endpoint applies
the same rotation, so OCR boxes line up with what the reviewer sees.
"""

import pytesseract
from PIL import Image, ImageOps

from app.config import get_settings
from app.extraction.layout import make_line
from app.extraction.model import Line, Word

OSD_MIN_CONFIDENCE = 2.0  # below this, OSD's answer is checked by trial OCR


def upright(img: Image.Image, rotation: int) -> Image.Image:
    return img.rotate(-rotation, expand=True) if rotation else img


def prepare(img: Image.Image) -> Image.Image:
    """Greyscale, and upscale small scans towards ~300 dpi: Tesseract's accuracy on small
    print drops sharply below that (measured on the supplied scans: mean word confidence
    88.7 -> 93.4, words under 50 confidence 22 -> 5)."""
    s = get_settings()
    img = img.convert("L")
    long_side = max(img.size)
    if long_side < s.ocr_target_long_side_px:
        scale = min(s.ocr_max_upscale, s.ocr_target_long_side_px / long_side)
        if scale > 1.1:
            img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    return img


def _trial_score(img: Image.Image) -> int:
    d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    return sum(
        len(t) for t, c in zip(d["text"], d["conf"], strict=False)
        if float(c) >= 70 and sum(ch.isalnum() for ch in t) >= 3
    )


def detect_rotation(img: Image.Image) -> tuple[int, str]:
    """Returns (clockwise rotation, method). Tesseract OSD first; when it fails or is unsure,
    OCR a reduced copy at each right angle and keep the orientation that reads best."""
    try:
        osd = pytesseract.image_to_osd(img, output_type=pytesseract.Output.DICT)
        angle, conf = int(osd["rotate"]) % 360, float(osd["orientation_conf"])
        if conf >= OSD_MIN_CONFIDENCE:
            return angle, "osd"
    except pytesseract.TesseractError:
        pass
    small = img.copy()
    small.thumbnail((1600, 1600))
    scores = {a: _trial_score(upright(small, a)) for a in (0, 90, 180, 270)}
    best = max(scores, key=lambda a: (scores[a], a == 0))
    return best, "trial"


def ocr_lines(img: Image.Image, *, offset=(0, 0), full_size=None) -> list[Line]:
    """OCR `img`; boxes are mapped into a page of `full_size` pixels at `offset` (used when
    OCRing one region of a larger page) and normalised to 0..1."""
    ox, oy = offset
    fw, fh = full_size or img.size
    d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    groups: dict[tuple[int, int, int], list[Word]] = {}
    for i, raw in enumerate(d["text"]):
        text = raw.strip()
        conf = float(d["conf"][i])
        if not text or conf < 0:
            continue
        x0, y0 = d["left"][i] + ox, d["top"][i] + oy
        x1, y1 = x0 + d["width"][i], y0 + d["height"][i]
        box = (round(x0 / fw, 4), round(y0 / fh, 4), round(x1 / fw, 4), round(y1 / fh, 4))
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        groups.setdefault(key, []).append(Word(text, box, round(conf, 1)))
    lines = []
    for words in groups.values():
        n = sum(len(w.text) for w in words)
        conf = round(sum(w.confidence * len(w.text) for w in words) / n, 1)
        lines.append(make_line(words, "ocr", conf))
    return lines


def open_image(data: bytes) -> Image.Image:
    import io

    img = Image.open(io.BytesIO(data))
    return ImageOps.exif_transpose(img)  # honour camera orientation metadata first
