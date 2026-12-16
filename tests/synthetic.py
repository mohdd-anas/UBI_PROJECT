"""Synthetic documents generated in code (no fixture files): digital PDFs, scans of them,
rotated photos, mixed pages, ruled multi-page tables, and an invoice layout unlike the
supplied fixtures. Everything is deterministic (fixed text, fixed positions, seeded noise)."""

import io
import random

import pymupdf
from PIL import Image, ImageDraw, ImageFilter

A4 = (595, 842)


def digital_pdf(pages: list[list[tuple[float, float, str]]], size=A4, fontsize=11, rotate: int = 0) -> bytes:
    """pages: list of [(x, y, text)] in PDF points (y = baseline from top)."""
    doc = pymupdf.open()
    for items in pages:
        page = doc.new_page(width=size[0], height=size[1])
        for x, y, t in items:
            page.insert_text((x, y), t, fontsize=fontsize)
        if rotate:
            page.set_rotation(rotate)
    data = doc.tobytes()
    doc.close()
    return data


def render(pdf: bytes, page_no: int = 1, dpi: int = 200) -> Image.Image:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        pix = doc[page_no - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def image_bytes(img: Image.Image, fmt="PNG") -> bytes:
    buf = io.BytesIO()
    img.convert("RGB" if fmt == "JPEG" else "L").save(buf, format=fmt, **({"quality": 90} if fmt == "JPEG" else {}))
    return buf.getvalue()


def scanned_pdf(images: list[Image.Image], size=A4) -> bytes:
    """A PDF whose pages are only images (no text layer), like a scanner produces."""
    doc = pymupdf.open()
    for img in images:
        page = doc.new_page(width=size[0], height=size[1])
        page.insert_image(page.rect, stream=image_bytes(img, "PNG"))
    data = doc.tobytes()
    doc.close()
    return data


def scribble(img: Image.Image, box: tuple[int, int, int, int], seed: int = 7, strokes: int = 40) -> Image.Image:
    """Draw seeded pen strokes in `box` (lightly blurred): a stand-in for an unreadable
    handwritten mark or strike-out. OCR must not present it as clear text."""
    rnd = random.Random(seed)
    img = img.copy()
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    for _ in range(strokes):
        pts = [(rnd.randint(x0, x1), rnd.randint(y0, y1)) for _ in range(4)]
        d.line(pts, fill=40, width=2)
    region = img.crop(box).filter(ImageFilter.GaussianBlur(0.8))
    img.paste(region, box[:2])
    return img


INVOICE_LINES = [
    (72, 80, "SAMPLE TRADING HOUSE"),
    (72, 100, "Invoice number: SYN-7781"),
    (72, 120, "Invoice date: 14 March 2026"),
    (330, 100, "Bill to: Example Buyer Pvt"),
    (330, 120, "Currency: INR"),
    (72, 170, "Item description"), (300, 170, "Qty"), (360, 170, "Rate"), (450, 170, "Amount"),
    (72, 195, "Copper wire coil"), (300, 195, "12"), (360, 195, "150.00"), (450, 195, "1,800.00"),
    (72, 220, "Brass fittings set"), (300, 220, "4"), (360, 220, "275.00"), (450, 220, "1,100.00"),
    (72, 245, "Insulation tape"), (300, 245, "30"), (360, 245, "20.00"), (450, 245, "600.00"),
    (360, 280, "Total"), (450, 280, "3,500.00"),
]


def ruled_table_pdf(header: list[str], rows_per_page: list[list[list[str]]], footer_rows=(), landscape=False,
                    col_widths=None, title="") -> bytes:
    """A bordered table split across pages, header repeated on every page; footer rows
    (e.g. totals) appended to the last page's table."""
    size = (842, 595) if landscape else A4
    n = len(header)
    widths = col_widths or [(size[0] - 100) / n] * n
    doc = pymupdf.open()
    for pi, rows in enumerate(rows_per_page):
        page = doc.new_page(width=size[0], height=size[1])
        if title:
            page.insert_text((50, 50), f"{title} - page {pi + 1}", fontsize=12)
        body = [header] + rows + (list(footer_rows) if pi == len(rows_per_page) - 1 else [])
        y = 80
        for r in body:
            x = 50
            for c, w in enumerate(widths):
                rect = pymupdf.Rect(x, y, x + w, y + 22)
                page.draw_rect(rect, color=(0, 0, 0), width=0.6)
                page.insert_text((x + 4, y + 15), r[c] if c < len(r) else "", fontsize=9)
                x += w
            y += 22
    data = doc.tobytes()
    doc.close()
    return data


def unfamiliar_invoice_pdf() -> bytes:
    """Landscape credit memo: right-aligned header block, EUR, a borderless 6-column grid
    with the amount FIRST, a discount row and two pages. Nothing like the demo fixtures."""
    doc = pymupdf.open()
    lines_p1 = [
        (560, 60, "CREDIT MEMO CM/2026/0042"),
        (560, 80, "Issued 2026-11-30  |  EUR"),
        (40, 60, "Fjordline Optics GmbH"),
        (40, 80, "Hafenstrasse 9, Musterstadt"),
        (40, 130, "Amount EUR"), (160, 130, "Ref"), (260, 130, "Article"), (520, 130, "Units"),
        (600, 130, "Each EUR"), (700, 130, "VAT"),
    ]
    articles = [("Lens cleaning kit", 3, "12.50"), ("Polarising filter 52mm", 2, "38.00"),
                ("Tripod quick plate", 5, "9.90"), ("Lens hood 58mm", 1, "14.00")]
    y = 155
    for i, (name, units, each) in enumerate(articles, start=1):
        amount = f"{units * float(each):.2f}"
        lines_p1 += [(40, y, amount), (160, y, f"R-{100 + i}"), (260, y, name), (520, y, str(units)),
                     (600, y, each), (700, y, "19%")]
        y += 22
    lines_p1 += [(40, y + 20, "Discount -5.00"), (40, y + 42, "Credit total EUR 186.00")]
    page = doc.new_page(width=842, height=595)
    for x, yy, t in lines_p1:
        page.insert_text((x, yy), t, fontsize=10)
    page2 = doc.new_page(width=842, height=595)
    for x, yy, t in [(40, 60, "Terms"), (40, 80, "Credit applies to order PO-55-REF only."),
                     (40, 100, "Questions: credit-desk@example.invalid")]:
        page2.insert_text((x, yy), t, fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data
