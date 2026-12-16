"""Digital-PDF tables via PyMuPDF's ruling-line detector, plus generic row typing.

Only the "lines" strategy is used: it relies on drawn cell borders and was exact on every
digital table we tried. The text-alignment strategy produced split headers on dense pages,
so borderless tables are left as layout rows (column gaps kept as TABs) rather than
risking a wrong grid.
"""

import re

from app.extraction.layout import norm_box
from app.extraction.model import Cell, Table, TableRow

# A row is a summary (not a line item) when its label says so. Generic accounting words only.
_TOTAL_LABEL = re.compile(
    r"^\s*(sub[\s-]?total|grand[\s-]?total|total|net\s+(amount|total|payable|value)|amount\s+(due|payable)"
    r"|balance\s+(due|payable)|invoice\s+(total|value)|round(ed|ing)?[\s-]?off|(net\s+)?taxable\s+(value|amount|total))\b",
    re.I,
)
_TAX_LABEL = re.compile(r"^\s*(cgst|sgst|igst|utgst|gst|vat|tax|cess|tds|tcs)\b", re.I)
_HAS_TOTAL = re.compile(r"\btotal\b", re.I)


def row_kind(texts: list[str], n_cols: int) -> str:
    filled = [t for t in texts if t.strip()]
    if not filled:
        return "item"
    label = filled[0]
    sparse = len(filled) <= max(2, n_cols // 2)
    if _TOTAL_LABEL.match(label):
        return "summary"
    if sparse and (_TAX_LABEL.match(label) or _HAS_TOTAL.search(label)):
        return "summary"
    return "item"


def _clean(v) -> str:
    return " ".join(str(v).split()) if v is not None else ""


def extract_tables(page, page_no: int, transform, width: float, height: float) -> list[Table]:
    """transform maps unrotated PDF coordinates to the displayed page (page.rotation_matrix)."""
    import pymupdf

    def box(b):
        if b is None:
            return None
        r = pymupdf.Rect(b) * transform
        return norm_box(r.x0, r.y0, r.x1, r.y1, width, height)

    try:
        found = page.find_tables(strategy="lines")
    except Exception:
        return []
    tables: list[Table] = []
    for t in found.tables:
        data = t.extract()
        if t.row_count < 2 or t.col_count < 2:
            continue
        n_cols = t.col_count
        rows: list[TableRow] = []
        header = [_clean(h) for h in (t.header.names if t.header else [])]
        if t.header and t.header.external:  # header sits above the detected grid
            rows.append(TableRow(0, "header", box(t.header.bbox),
                                 [Cell(i, h, None) for i, h in enumerate(header)]))
        for i, (row, texts) in enumerate(zip(t.rows, data, strict=False)):
            texts = [_clean(x) for x in texts]
            kind = "header" if (i == 0 and not (t.header and t.header.external)) else row_kind(texts, n_cols)
            cells = [Cell(c, texts[c] if c < len(texts) else "", box(cb)) for c, cb in enumerate(row.cells)]
            rows.append(TableRow(len(rows), kind, box(row.bbox), cells))
        tables.append(Table(id=f"p{page_no}-t{len(tables) + 1}", bbox=box(t.bbox), source="text_layer",
                            header=header, rows=rows, n_cols=n_cols))
    return tables


def _norm_header(h: list[str]) -> tuple[str, ...]:
    return tuple(re.sub(r"\W+", "", x).lower() for x in h)


def link_continued_tables(pages) -> None:
    """A table whose header repeats the header of the last table on the previous page is
    treated as its continuation (multi-page invoices and registers)."""
    for prev, cur in zip(pages, pages[1:], strict=False):
        if not prev.tables or not cur.tables:
            continue
        last, first = prev.tables[-1], cur.tables[0]
        if first.n_cols == last.n_cols and _norm_header(first.header) == _norm_header(last.header) and any(first.header):
            first.continued_from = last.id
            last.continues_on = first.id
