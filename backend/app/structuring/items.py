"""Line items from Phase 3 output, without knowing the layout in advance.

1. Find line-item tables by their HEADER: columns are mapped to roles with header
   synonyms (Description/Item/Particulars, Qty/Quantity, Rate/Unit price, Amount/Value/...).
   A table qualifies when it has an amount column plus a description or code column.
2. Digital PDFs: Phase 3 tables (cells with boxes; continuation across pages).
   Scanned pages: a header row is found among OCR rows; each following row's segments are
   placed into the header's columns by horizontal overlap.
3. Rows typed as summary (subtotal/tax/total) and rows without a description/code (e.g. a
   'Handling: INR 300.00' charge printed inside the grid) are NOT line items.
4. Values: Decimal; missing cells -> None; unreadable/illegible cells -> None + needs_review;
   uncertain OCR cells are parsed but the item is needs_review. Raw cell text is kept.
"""

import re
from decimal import Decimal

from app.structuring.page import Evidence, Page, Row, worst
from app.structuring.result import LineItem
from app.structuring.values import parse_amount, parse_percent, parse_quantity

ROLE_PATTERNS = [
    ("hsn", re.compile(r"\b(hsn|sac)\b")),
    ("sku", re.compile(r"\b(sku|item\s*code|product\s*code|code|part\s*(no|number)|article\s*no|ref)\b")),
    ("tax_rate", re.compile(r"%|\b(gst|igst|cgst|sgst|vat|tax\s*rate)\b")),
    ("uom", re.compile(r"^(uom|unit|units?\s+of\s+measure)$")),
    ("quantity", re.compile(r"\b(qty|quantity|units|nos|pcs|count)\b")),
    ("unit_price", re.compile(r"\b(rate|unit\s*price|price|each|unit\s*cost|mrp)\b")),
    ("amount", re.compile(r"\b(amount|value|taxable|line\s*total|total|net|gross)\b")),
    ("description", re.compile(r"\b(description|item|particulars|goods|article|product|details|service|name)\b")),
]
AMOUNT_PREFERENCE = ["amount", "taxable", "net", "value", "line total", "total", "gross"]


def header_role(text: str) -> str | None:
    t = re.sub(r"\s+", " ", text.lower()).strip()
    for role, rx in ROLE_PATTERNS:
        if rx.search(t):
            return role
    return None


def header_roles(headers: list[str]) -> dict[int, str]:
    """Column index -> role. When several columns look like 'amount', keep the best one.
    'Label: value' cells and long text are never column headers."""
    roles = {i: r for i, h in enumerate(headers) if ":" not in h and len(h) <= 40 and (r := header_role(h))}
    amount_cols = [i for i, r in roles.items() if r == "amount"]
    if len(amount_cols) > 1:
        def rank(i):
            h = headers[i].lower()
            return next((k for k, w in enumerate(AMOUNT_PREFERENCE) if w in h), len(AMOUNT_PREFERENCE))
        keep = min(amount_cols, key=rank)
        for i in amount_cols:
            if i != keep:
                roles[i] = "amount_other"
    seen = set()
    for i in sorted(roles):  # first column wins for every other role
        if roles[i] in seen and roles[i] != "amount_other":
            roles[i] = roles[i] + "_other"
        seen.add(roles[i])
    return roles


def is_item_table(roles: dict[int, str]) -> bool:
    values = set(roles.values())
    return "amount" in values and bool({"description", "sku"} & values)


def _make_item(cells: dict[str, tuple[str, str]], page_no: int, evidence: Evidence, source: str,
               index: int) -> LineItem | None:
    """cells: role -> (raw text, status). Returns None for rows that are not items."""
    text = {r: v[0].strip() for r, v in cells.items()}
    status = {r: v[1] for r, v in cells.items()}
    if not (text.get("description") or text.get("sku")):
        return None  # charge/summary row printed inside the grid
    notes: list[str] = []

    def number(role, parser):
        raw = text.get(role)
        if not raw:
            return None
        if status.get(role) == "illegible":
            notes.append(f"{role} unreadable; not guessed")
            return None
        v = parser(raw)
        if v is None:
            notes.append(f"{role} '{raw}' is not a number; left empty")
        return v

    amount = number("amount", parse_amount)
    unit_price = number("unit_price", parse_amount)
    qty_raw = text.get("quantity")
    quantity, uom = (None, None)
    if qty_raw:
        if status.get("quantity") == "illegible":
            notes.append("quantity unreadable; not guessed")
        else:
            quantity, uom = parse_quantity(qty_raw)
            if quantity is None:
                notes.append(f"quantity '{qty_raw}' is not a number; left empty")
    if text.get("uom"):
        uom = text["uom"]
    tax_rate = parse_percent(text.get("tax_rate")) if text.get("tax_rate") else None
    if amount is None and quantity is None and unit_price is None:
        return None
    item_status = worst(status.values())
    if notes and item_status == "clear":
        item_status = "needs_review"
    if item_status in ("uncertain", "illegible"):
        item_status = "needs_review"  # an uncertain number is never trusted silently
    return LineItem(index=index, page_no=page_no, description=text.get("description") or None,
                    quantity=quantity, uom=uom, unit_price=unit_price, amount=amount, sku=text.get("sku") or None,
                    hsn=text.get("hsn") or None, tax_rate=tax_rate, status=item_status,
                    raw_cells={r: t for r, t in text.items() if t}, evidence=evidence, source=source, notes=notes)


# ------------------------------------------------------------------ digital tables


def _row_lines(page: Page, table_id: str, bbox) -> list[str]:
    if not bbox:
        return []
    return [l.id for l in page.lines_by_id.values()
            if l.table_id == table_id and bbox[1] - 0.002 <= (l.bbox[1] + l.bbox[3]) / 2 <= bbox[3] + 0.002]


def items_from_tables(pages: list[Page]) -> tuple[list[LineItem], set[str], set[int]]:
    """Returns (items, line ids used by item rows, pages that have an item table)."""
    items: list[LineItem] = []
    used: set[str] = set()
    found: set[int] = set()
    roles_by_table: dict[str, dict[int, str]] = {}
    for page in pages:
        for t in page.tables:
            roles = header_roles(t["header"])
            if not is_item_table(roles) and t.get("continued_from") in roles_by_table:
                roles = roles_by_table[t["continued_from"]]
            if not is_item_table(roles):
                continue
            found.add(page.page_no)
            roles_by_table[t["id"]] = roles
            for r in t["rows"]:
                if r["kind"] != "item":
                    continue
                cells = {roles[c["col"]]: (c["text"], "clear") for c in r["cells"] if c["col"] in roles}
                line_ids = _row_lines(page, t["id"], r["bbox"])
                ev = Evidence(page.page_no, line_ids, tuple(r["bbox"]) if r["bbox"] else None,
                              " | ".join(c["text"] for c in r["cells"]), "clear")
                item = _make_item(cells, page.page_no, ev, t["id"], len(items) + 1)
                if item:
                    items.append(item)
                    used.update(line_ids)
    return items, used, found


# ------------------------------------------------------------------ OCR rows


STOP_LABEL = re.compile(r"^\s*(page\s+)?(sub[\s-]?total|total|grand\s+total|net\s+taxable|taxable\s+value|amount\s+(due|payable)"
                        r"|balance|printed\s+total|tax\s+and|igst|cgst|sgst|gst\b|vat\b)", re.I)


def items_from_rows(pages: list[Page], skip: set[int]) -> tuple[list[LineItem], set[str], bool]:
    """Pages without a detected item table (scans, or digital pages whose grid Phase 3 did
    not recognise): find a header row among the visual rows and read the rows under it."""
    items: list[LineItem] = []
    used: set[str] = set()
    found = False
    for page in pages:
        if page.page_no in skip:
            continue
        columns: list[tuple[float, float, str]] | None = None
        for row in page.rows:
            if any(s.table_id for s in row.segments):
                continue
            roles = header_roles([s.text for s in row.segments])
            if is_item_table(roles) and len(roles) >= 3:
                columns = [(row.segments[i].bbox[0], row.segments[i].bbox[2], r) for i, r in roles.items()]
                found = True
                continue
            if columns is None:
                continue
            if STOP_LABEL.match(row.segments[0].text) or not any(re.search(r"\d", s.text) for s in row.segments):
                columns = None if STOP_LABEL.match(row.segments[0].text) else columns
                continue
            item = _row_item(row, columns, page.page_no, len(items) + 1)
            if item:
                items.append(item)
                used.update(item.evidence.line_ids)
    return items, used, found


def _row_item(row: Row, columns, page_no: int, index: int) -> LineItem | None:
    cells: dict[str, list] = {}
    unassigned = []
    for seg in row.segments:
        best, best_overlap = None, 0.0
        for x0, x1, role in columns:
            overlap = min(seg.bbox[2], x1 + 0.03) - max(seg.bbox[0], x0 - 0.03)
            if overlap > best_overlap:
                best, best_overlap = role, overlap
        if best is None:
            unassigned.append(seg)
        else:
            cells.setdefault(best, []).append(seg)
    merged = {r: (" ".join(s.text for s in segs), worst(s.status for s in segs)) for r, segs in cells.items()}
    ev = row.evidence()
    item = _make_item(merged, page_no, ev, "rows", index)
    if item and unassigned:
        item.raw_cells["unassigned"] = " | ".join(s.text for s in unassigned)
    return item


def line_items(pages: list[Page]) -> tuple[list[LineItem], set[str], bool]:
    items, used, table_pages = items_from_tables(pages)
    row_items, row_used, row_found = items_from_rows(pages, skip=table_pages)
    for it in row_items:
        it.index = len(items) + 1
        items.append(it)
    items.sort(key=lambda i: (i.page_no, i.evidence.bbox[1] if i.evidence.bbox else 0))
    for n, it in enumerate(items, start=1):
        it.index = n
    return items, used | row_used, bool(table_pages) or row_found


def sum_amounts(items: list[LineItem]) -> Decimal | None:
    if not items or any(i.amount is None for i in items):
        return None
    return sum((i.amount for i in items), Decimal(0))

