"""Render one page of an original document as a PNG for the evidence viewer.
The rotation applied during extraction is applied here too, so normalised evidence
boxes line up with the image."""

import io

from PIL import Image

from app.extraction.ocr import open_image, upright


def render_page_png(content_type: str, data: bytes, page_no: int, rotation: int, max_px: int) -> bytes:
    if content_type == "application/pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            page = pdf[page_no - 1]
            zoom = min(max_px / max(page.rect.width, page.rect.height), 300 / 72)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            img = Image.frombytes("RGB" if pix.n == 3 else "RGBA", (pix.width, pix.height), pix.samples)
    else:
        img = open_image(data)
        img = img.convert("RGB")
    img = upright(img, rotation)
    img.thumbnail((max_px, max_px))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
