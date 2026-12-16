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


def structure_bytes(data: bytes, content_type: str = "application/pdf", provider=None):
    """Extract (Phase 3) then structure (Phase 4) in memory, exactly as the worker does,
    via the same JSON round-trip the database applies to stored layouts."""
    import json

    from app.extraction.pipeline import extract_document
    from app.structuring.structure import structure_document

    ext = extract_document(content_type, data)
    rows = [{"page_no": p.page_no, "method": p.method, "width": p.width, "height": p.height,
             "layout": json.loads(json.dumps({**p.layout_json(), "quality": p.quality}, default=float))}
            for p in ext.pages]
    return structure_document(rows, provider)


def invoice_pdf(lines: list[tuple[float, float, str]], header: list[str], rows: list[list[str]],
                after: list[tuple[float, float, str]] = (), table_y: float = 200, col_widths=None,
                summary_rows: list[list[str]] = (), size=A4) -> bytes:
    """One-page invoice: free text `lines` (x, y, text), a ruled item table at `table_y`
    (header + rows + optional summary rows inside the grid), then `after` lines placed
    relative to the bottom of the table (y offsets)."""
    doc = pymupdf.open()
    page = doc.new_page(width=size[0], height=size[1])
    for x, y, t in lines:
        page.insert_text((x, y), t, fontsize=10)
    n = len(header)
    widths = col_widths or [(size[0] - 100) / n] * n
    y = table_y
    for r in [header] + rows + list(summary_rows):
        x = 50
        for c, w in enumerate(widths):
            page.draw_rect(pymupdf.Rect(x, y, x + w, y + 22), color=(0, 0, 0), width=0.6)
            if c < len(r) and r[c]:
                page.insert_text((x + 4, y + 15), r[c], fontsize=9)
            x += w
        y += 22
    for x, dy, t in after:
        page.insert_text((x, y + dy), t, fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def party_block_invoice(manufacturer: str | None, seller="Harbour Tools Ltd", seller_gstin="29ABCDE1234F1Z5",
                        manufacturer_gstin: str | None = None) -> bytes:
    """Heading-style party blocks (SELLER | BUYER) with an optional Manufacturer line."""
    lines = [
        (50, 50, "TAX INVOICE"),
        (50, 70, "Invoice No: HT-9001"), (330, 70, "Invoice Date: 05/11/2026"),
        (50, 100, "SELLER"), (330, 100, "BUYER"),
        (50, 118, f"Name: {seller}"), (330, 118, "Name: Lakeside Builders"),
        (50, 136, f"GSTIN: {seller_gstin}"), (330, 136, "GSTIN: 27PQRSX6789K1Z2"),
    ]
    if manufacturer:
        lines.append((50, 154, f"Manufacturer: {manufacturer}"))
    if manufacturer_gstin:
        lines.append((50, 172, f"Manufacturer GSTIN: {manufacturer_gstin}"))
    return invoice_pdf(lines, ["Description", "Qty", "Rate", "Amount"],
                       [["Torque wrench", "2", "1,500.00", "3,000.00"]],
                       after=[(330, 25, "Total: INR 3,000.00")], table_y=200)


def wrap_text(page, x: float, y: float, text: str, width_chars: int = 95, fontsize: float = 9.5) -> float:
    """Insert `text` word-wrapped at `width_chars`; returns the next free y."""
    import textwrap

    for line in textwrap.wrap(text, width_chars):
        page.insert_text((x, y), line, fontsize=fontsize)
        y += fontsize + 4
    return y


def agreement_pdf(sections: list[tuple[str, str, list[tuple[str, str]]]], title="Master Logistics Agreement",
                  footer="CONFIDENTIAL TEST AGREEMENT") -> bytes:
    """One numbered section per page: (number, title, [(subtitle, paragraph)]), with a running
    header and a 'Page n of N' footer on every page (page furniture)."""
    doc = pymupdf.open()
    n = len(sections)
    for i, (num, sec_title, subs) in enumerate(sections, start=1):
        page = doc.new_page(width=A4[0], height=A4[1])
        page.insert_text((50, 40), title, fontsize=10)
        y = 90
        page.insert_text((50, y), f"{num}. {sec_title}", fontsize=12)
        y += 28
        for k, (sub_title, para) in enumerate(subs, start=1):
            page.insert_text((50, y), f"{num}.{k} {sub_title}", fontsize=10.5)
            y = wrap_text(page, 50, y + 18, para) + 14
        page.insert_text((50, A4[1] - 30), f"{footer}   Page {i} of {n}", fontsize=8)
    data = doc.tobytes()
    doc.close()
    return data


BOILER = ("Each party keeps copies of the records it submits and the receiving desk acknowledges the packet. "
          "A supervisor may reopen the record if a later document changes the classification.")


def logistics_agreement() -> bytes:
    """12 sections; a general 30-day claim rule in section 1 (decoy), a refrigerated-goods
    discussion without a deadline in section 7 (decoy), and the operative 5-business-day rule
    for refrigerated perishables buried in section 10."""
    secs = []
    for i in range(1, 13):
        subs = [("Scope", f"This section covers topic {i} of the arrangement between the carrier and the shipper. {BOILER}")]
        if i == 1:
            subs.append(("Claims", "Claims for ordinary late delivery must be lodged within 30 days of the planned delivery date."))
        elif i == 7:
            subs.append(("Refrigerated cargo handling", "Refrigerated perishable cargo must be logged with probe readings at "
                         "every handover. Readings are evidence only and do not set any claim period."))
        elif i == 10:
            subs.append(("Perishable claims", "For refrigerated perishable shipments that arrive late, a claim must be lodged "
                         "within 5 business days of the planned delivery date. This rule replaces the general claims period "
                         "in section 1 for that cargo."))
        else:
            subs.append(("Procedure", f"Operational procedure {i} applies. {BOILER}"))
        secs.append((str(i), ["Definitions", "Dispatch", "Capacity", "Packaging", "Pickup", "Transfers", "Cold storage",
                              "Freight", "Disputes", "Special cargo", "Retention", "Closeout"][i - 1], subs))
    return agreement_pdf(secs)
