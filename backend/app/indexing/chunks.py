"""Evidence-oriented chunking: Phase 3 page layouts + Phase 4 structured result -> chunks.

Chunk kinds
  clause     text under a numbered heading ("13.2 Operative requirement"), with its section
             path ("13. Schedule C: ..." > "13.2 ...") kept as context. One clause = one chunk;
             unrelated clauses are never merged to reach a size. Long clauses split only at
             paragraph breaks.
  text       text under an unnumbered heading or no heading (paragraph groups)
  table_row  one row of a Phase 3 table, written as "Header: value | Header: value"
  fact_card  a short statement built ONLY from Phase 4 structured fields (seller, manufacturer,
             registrant, document summary), each with that field's source evidence

Every chunk keeps: 1-based page(s), section path, the passage text, parent context (document
title + section headings), source line ids and a bbox on its first page.

Repeated page furniture (running headers/footers, "Page 3 of 24") is detected per document
(the same normalised line on at least half the pages) and left out of chunks; the document
title is kept as context instead.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from app.extraction.layout import union
from app.structuring.page import Page, Row, load_page

CHUNKER_VERSION = "chunk/1"
MAX_CHARS = 1400

NUMBERED_HEADING = re.compile(
    r"^(?:(?:section|clause|article)\s+)?(\d{1,3}(?:\.\d{1,3}){0,3})\.?\s+([A-Za-z][^\n]{0,90})$", re.I)
NAMED_HEADING = re.compile(r"^(schedule|annex(?:ure)?|appendix|exhibit|part)\s+[A-Z0-9]{1,4}\b.{0,80}$", re.I)
PAGE_FURNITURE = re.compile(r"\bpage\s+\d+\s+(of|/)\s+\d+\b", re.I)


@dataclass
class Chunk:
    kind: str
    page_no: int
    page_end: int
    section_path: list[str]
    text: str
    context: str
    line_ids: list[str] = field(default_factory=list)
    bbox: tuple | None = None
    meta: dict = field(default_factory=dict)

    @property
    def embed_text(self) -> str:
        return f"{self.context}\n{self.text}" if self.context else self.text


def _norm(t: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", t.strip().lower()))


def _heading(text: str) -> tuple[int, str] | None:
    """(level, title) for a heading line, else None. A wrapped sentence that happens to
    start with a number ("01. An incident notice is ...") is not a heading."""
    t = text.strip()
    if len(t) > 100 or "\t" in t:
        return None
    if m := NUMBERED_HEADING.match(t):
        rest = m.group(2)
        if ". " in rest or rest.endswith(".") or len(rest.split()) > 12:
            return None
        number = ".".join(str(int(p)) for p in m.group(1).split("."))
        return number.count(".") + 1, f"{number}. {rest}" if "." not in number else f"{number} {rest}"
    if NAMED_HEADING.match(t) and not t.endswith("."):
        return 1, t
    letters = [c for c in t if c.isalpha()]
    if 2 <= len(t.split()) <= 8 and len(letters) >= 6 and all(c.isupper() for c in letters) and not t.endswith("."):
        return 1, t  # ALL-CAPS block heading ("INCIDENT INTAKE")
    return None


def _in_margin(row: Row) -> bool:
    top = min(s.bbox[1] for s in row.segments)
    return top < 0.10 or top > 0.92


def _furniture(pages: list[Page]) -> set[str]:
    """Running headers/footers: the same normalised line in the top or bottom margin of at
    least half the pages. Repeated body text (boilerplate clauses) is NOT furniture."""
    if len(pages) < 3:
        return set()
    seen = Counter()
    for p in pages:
        seen.update({_norm(r.text) for r in p.rows if _in_margin(r) and not any(s.table_id for s in r.segments)})
    return {t for t, n in seen.items() if n >= max(2, len(pages) // 2)}


def _title(pages: list[Page]) -> str:
    for r in pages[0].rows[:3] if pages else []:
        t = r.text.replace("\t", " ").strip()
        if len(t) >= 4:
            return t
    return ""


def _row_text(row: Row) -> str:
    return " | ".join(s.text for s in row.segments)


class _Builder:
    def __init__(self, doc_context: str):
        self.doc_context = doc_context
        self.chunks: list[Chunk] = []
        self.rows: list[tuple[int, Row]] = []
        self.path: list[tuple[int, str]] = []
        self.numbered = False

    def heading(self, level: int, title: str, numbered: bool) -> None:
        self.flush()
        self.path = [p for p in self.path if p[0] < level] + [(level, title)]
        self.numbered = numbered

    def add(self, page_no: int, row: Row) -> None:
        self.rows.append((page_no, row))

    def flush(self) -> None:
        if not self.rows:
            return
        groups, current, size = [], [], 0
        for page_no, row in self.rows:
            t = _row_text(row)
            if current and size + len(t) > MAX_CHARS and self._paragraph_break(current[-1], (page_no, row)):
                groups.append(current)
                current, size = [], 0
            current.append((page_no, row))
            size += len(t) + 1
        groups.append(current)
        for g in groups:
            self._emit(g)
        self.rows = []

    @staticmethod
    def _paragraph_break(prev, cur) -> bool:
        (pp, pr), (cp, cr) = prev, cur
        if pp != cp:
            return True
        gap = cr.segments[0].bbox[1] - pr.segments[0].bbox[3]
        height = pr.segments[0].bbox[3] - pr.segments[0].bbox[1]
        return gap > 0.8 * height

    def _emit(self, group) -> None:
        pages = [p for p, _ in group]
        first = pages[0]
        text = "\n".join(re.sub(r"\s+", " ", _row_text(r)).strip() for _, r in group).strip()
        if len(text) < 3:
            return
        titles = [t for _, t in self.path]
        heading = titles[-1] if titles else None
        body = f"{heading}\n{text}" if heading else text
        context = " > ".join([self.doc_context] + titles[:-1]) if titles else self.doc_context
        rows_first = [r for p, r in group if p == first]
        line_ids = list(dict.fromkeys(s.line_id for _, r in group for s in r.segments))
        bbox = union(s.bbox for r in rows_first for s in r.segments)
        self.chunks.append(Chunk("clause" if self.numbered and heading else "text", first, pages[-1], titles,
                                 body, context, line_ids, bbox))


def prose_chunks(pages: list[Page], title: str) -> list[Chunk]:
    furniture = _furniture(pages)
    b = _Builder(title)
    for page in pages:
        for row in page.rows:
            if any(s.table_id for s in row.segments):
                continue
            t = row.text.strip()
            if not t or (_in_margin(row) and (_norm(t) in furniture or PAGE_FURNITURE.search(t))):
                continue
            h = _heading(t)
            if h:
                b.heading(h[0], h[1], numbered=bool(NUMBERED_HEADING.match(t)))
                continue
            b.add(page.page_no, row)
    b.flush()
    return b.chunks


def table_chunks(pages: list[Page], title: str) -> list[Chunk]:
    out = []
    header_by_table: dict[str, list[str]] = {}
    for page in pages:
        for t in page.tables:
            header = t["header"] or header_by_table.get(t.get("continued_from") or "", [])
            header_by_table[t["id"]] = header
            for r in t["rows"]:
                if r["kind"] == "header":
                    continue
                cells = {c["col"]: c["text"] for c in r["cells"] if c["text"].strip()}
                if not cells:
                    continue
                parts = [f"{header[i]}: {v}" if i < len(header) and header[i] else v for i, v in sorted(cells.items())]
                line_ids = [l.id for l in page.lines_by_id.values()
                            if l.table_id == t["id"] and r["bbox"] and r["bbox"][1] - 0.002 <= (l.bbox[1] + l.bbox[3]) / 2 <= r["bbox"][3] + 0.002]
                out.append(Chunk("table_row", page.page_no, page.page_no, [],
                                 " | ".join(parts), f"{title} > table {t['id']} ({' | '.join(h for h in header if h)})",
                                 line_ids, tuple(r["bbox"]) if r["bbox"] else None,
                                 {"table_id": t["id"], "row_index": r["index"], "row_kind": r["kind"]}))
    return out


# ------------------------------------------------------------------ fact cards


ROLE_LABEL = {"seller": "Seller (supplier)", "bill_to": "Buyer (bill to)", "ship_to": "Consignee (ship to)",
              "manufacturer": "Manufacturer", "gst_registrant": "GST registrant"}
TYPE_LABEL = {"invoice": "invoice", "credit_note": "credit note", "gst_registration": "GST registration record",
              "agreement": "agreement", "notice": "notice", "register": "register", "other": "document"}


def _goods(structured: dict) -> list[str]:
    out = []
    for item in structured.get("line_items", []):
        d = (item.get("description") or "").strip()
        if not d:
            continue
        head, _, tail = d.rpartition(" / ")
        if head and any(ch.isdigit() for ch in tail):  # drop trailing "/ lot 07"-style qualifiers
            d = head
        if d not in out:
            out.append(d)
    return out[:12]


def _ev_parts(*fields: dict | None):
    pages, ids, boxes = [], [], []
    for f in fields:
        if f and f.get("evidence"):
            e = f["evidence"]
            pages.append(e["page_no"])
            ids += e["line_ids"]
            if e.get("bbox") and e["page_no"] == (pages[0] if pages else e["page_no"]):
                boxes.append(tuple(e["bbox"]))
    return pages, list(dict.fromkeys(ids)), (union(boxes) if boxes else None)


def _gstin_text(g: dict) -> str:
    if g["status"] == "needs_review":
        problems = "; ".join((g.get("checks") or {}).get("problems", [])[:2])
        return f"GSTIN as printed/read: {g['value']} (fails the GSTIN format check: {problems}; needs review, not corrected)"
    return f"GSTIN: {g['value']}"


def fact_cards(structured: dict | None, title: str) -> list[Chunk]:
    """Statements built only from Phase 4 fields; every line keeps that field's evidence.
    Nothing is inferred: a party without a printed GSTIN simply has no GSTIN line."""
    if not structured:
        return []
    dtype = structured["document_type"]["type"]
    if dtype not in ("invoice", "credit_note", "gst_registration"):
        return []
    fields = structured.get("fields") or {}
    number = (fields.get("invoice_number") or {}).get("value")
    date = (fields.get("invoice_date") or {}).get("value")
    doc_ref = f"{TYPE_LABEL[dtype]} {number}" if number else TYPE_LABEL[dtype]
    if date:
        doc_ref += f" dated {date}"
    goods = _goods(structured)
    cards = []
    for role, party in (structured.get("parties") or {}).items():
        name, gstin = party.get("name"), party.get("gstin")
        if not name and not gstin:
            continue
        lines = [f"{ROLE_LABEL[role]} on {doc_ref}: {name['value'] if name else '(name not found)'}"
                 + (" (uncertain reading)" if name and name["status"] != "clear" else "") + "."]
        if gstin:
            lines.append(f"{ROLE_LABEL[role]} {_gstin_text(gstin)}.")
        for key in ("trade_name", "registration_number", "effective_from"):
            if party.get(key):
                lines.append(f"{key.replace('_', ' ').capitalize()}: {party[key]['value']}.")
        if role in ("seller", "manufacturer") and goods:
            lines.append(f"Goods on this {TYPE_LABEL[dtype]}: {'; '.join(goods)}.")
        pages, ids, bbox = _ev_parts(name, gstin)
        if not pages:
            continue
        cards.append(Chunk("fact_card", pages[0], max(pages), [], " ".join(lines), f"{title} > structured facts",
                           ids, bbox, {
                               "role": role, "name": name["value"] if name else None,
                               "gstin": gstin["value"] if gstin else None,
                               "gstin_status": gstin["status"] if gstin else None,
                               "document_type": dtype, "document_number": number, "goods": goods,
                               "evidence": {"name": name and name["evidence"], "gstin": gstin and gstin["evidence"]},
                           }))
    if dtype in ("invoice", "credit_note"):
        totals = structured.get("totals") or {}
        parts = [f"Summary of {doc_ref}."]
        cur = (fields.get("currency") or {}).get("value")
        if structured.get("line_items"):
            parts.append(f"{len(structured['line_items'])} line items" + (f": {'; '.join(goods)}." if goods else "."))
        for key, label in (("subtotal", "Subtotal"), ("total", "Total / amount due")):
            if totals.get(key):
                parts.append(f"{label} as printed: {cur or ''} {totals[key]['value']}.".replace("  ", " "))
        if totals.get("tax_total"):
            parts.append(f"Tax as printed: {totals['tax_total']}.")
        for w in structured.get("warnings", []):
            if w["code"] in ("TOTAL_MISMATCH", "ROWS_VS_SUBTOTAL_MISMATCH", "TOTAL_MISSING"):
                parts.append(f"Check: {w['message']}")
        anchor = totals.get("total") or fields.get("invoice_number")
        pages, ids, bbox = _ev_parts(fields.get("invoice_number"), totals.get("total"))
        if pages:
            cards.append(Chunk("fact_card", min(pages), max(pages), [], " ".join(parts), f"{title} > structured facts",
                               ids, bbox, {"role": "document", "document_type": dtype, "document_number": number,
                                           "goods": goods, "anchor": anchor and anchor.get("label")}))
    return cards


def build_chunks(page_rows: list[dict], structured: dict | None, filename: str) -> list[Chunk]:
    pages = [load_page(r) for r in sorted(page_rows, key=lambda r: r["page_no"])]
    dtype = (structured or {}).get("document_type", {}).get("type", "other")
    title = _title(pages) or filename
    title = f"{title} ({TYPE_LABEL.get(dtype, 'document')}, file {filename})"
    return prose_chunks(pages, title) + table_chunks(pages, title) + fact_cards(structured, title)
