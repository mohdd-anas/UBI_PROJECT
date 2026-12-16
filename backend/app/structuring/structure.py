"""Structured extraction orchestrator: Phase 3 pages -> StructuredDocument.

  classify  ->  invoice / credit note: fields, parties, line items, totals, reconciliation
            ->  GST registration: the registrant's identity only
            ->  register: row counts by section, tables preserved (not forced into invoices)
            ->  agreement / notice / other: type only (search handles their text)
Uncertainty never raises: it becomes a status (uncertain / needs_review) and a warning.
"""

import re
from collections import Counter

from app.llm.fields import FieldProvider, UnavailableFieldProvider
from app.structuring import fields as F
from app.structuring.assist import fill_missing
from app.structuring.classify import classify
from app.structuring.items import line_items
from app.structuring.page import Page, load_page
from app.structuring.reconcile import reconcile
from app.structuring.result import PARTY_ROLES, Party, StructuredDocument, Warning
from app.structuring.totals import LABELS, find_totals

STRUCTURER_VERSION = "structure/1"
MANDATORY = {
    "invoice": ["invoice_number", "invoice_date", "currency"],
    "credit_note": ["invoice_number", "invoice_date", "currency", "original_invoice_reference"],
}


def structure_document(page_rows: list[dict], provider: FieldProvider | None = None) -> StructuredDocument:
    provider = provider or UnavailableFieldProvider("none", "not provided")
    pages = [load_page(r) for r in sorted(page_rows, key=lambda r: r["page_no"])]
    items, item_lines, has_item_table = line_items(pages)
    has_total = any(rx.match(s.text) for p in pages for r in p.rows for s in r.segments
                    for k, rx in LABELS if k == "total")
    cls = classify(pages, has_item_table=has_item_table, has_total_label=has_total)
    doc = StructuredDocument(cls.as_dict(), parties={r: Party() for r in PARTY_ROLES},
                             provider={"fields": provider.name, "available": provider.available})
    if cls.confidence == "low":
        doc.warnings.append(Warning("CLASSIFICATION_UNCERTAIN", "info",
                                    f"document type '{cls.type}' is a low-confidence guess: {cls.scores}"))

    if cls.type in ("invoice", "credit_note"):
        _invoice(doc, pages, items, item_lines, provider)
    elif cls.type == "gst_registration":
        doc.parties["gst_registrant"] = F.registrant(pages, doc.warnings)
    elif cls.type == "register":
        doc.register = register_summary(pages)
    _downgrade_low_quality(doc, pages)
    return doc


def _invoice(doc: StructuredDocument, pages: list[Page], items, item_lines, provider) -> None:
    doc.fields = {
        "invoice_number": F.invoice_number(pages, doc.document_type),
        "invoice_date": F.document_date(pages),
        "currency": F.currency(pages),
        "original_invoice_reference": F.original_reference(pages) if doc.document_type == "credit_note" else None,
        "purchase_order": F.purchase_order(pages) if doc.document_type == "invoice" else None,
    }
    parties = F.extract_parties(pages, doc.document_type, doc.warnings)
    doc.parties.update(parties)
    doc.line_items = items
    find_totals(pages, item_lines, doc)
    fill_missing(doc.fields, MANDATORY[doc.document_type], doc.document_type, pages, provider, doc.warnings)

    for name in MANDATORY[doc.document_type]:
        if doc.fields.get(name) is None:
            doc.warnings.append(Warning("FIELD_MISSING", "review", f"{name.replace('_', ' ')} was not found; left empty"))
    if doc.parties["seller"].name is None:
        doc.warnings.append(Warning("FIELD_MISSING", "review", "seller name was not found; left empty"))
    if not items:
        doc.warnings.append(Warning("NO_LINE_ITEMS", "review", "no line-item table could be identified"))
    if doc.total is None:
        doc.warnings.append(Warning("TOTAL_MISSING", "review", "no document total / amount due is printed or readable; "
                                    "left empty (page subtotals are not document totals)"))
    review_items = [i for i in items if i.status != "clear"]
    if review_items:
        doc.warnings.append(Warning("ITEMS_NEED_REVIEW", "review",
                                    f"{len(review_items)} line item(s) contain uncertain or unreadable values: items "
                                    + ", ".join(str(i.index) for i in review_items),
                                    evidence=[i.evidence for i in review_items]))
    if doc.document_type == "credit_note" and doc.total is not None and doc.total.value > 0:
        doc.warnings.append(Warning("CREDIT_NOTE_POSITIVE_TOTAL", "info",
                                    "credit note total is printed as a positive amount; kept as printed"))
    reconcile(doc)


def _downgrade_low_quality(doc: StructuredDocument, pages: list[Page]) -> None:
    low = {p.page_no for p in pages if p.quality == "low"}
    if not low:
        return
    touched = 0
    values = [f for f in doc.fields.values() if f] + [doc.subtotal, doc.total] + doc.taxes + doc.charges
    values += [x for p in doc.parties.values() for x in (p.name, p.gstin, *p.extra.values())]
    for f in [v for v in values if v]:
        if f.evidence and f.evidence.page_no in low and f.status == "clear":
            f.status, touched = "uncertain", touched + 1
    for i in doc.line_items:
        if i.page_no in low and i.status == "clear":
            i.status, touched = "needs_review", touched + 1
    if touched:
        doc.warnings.append(Warning("LOW_QUALITY_SOURCE", "review",
                                    f"{touched} value(s) come from low-quality OCR pages {sorted(low)}; unverified"))


def register_summary(pages: list[Page]) -> dict:
    """Keeps a register's own structure: rows per table, counts by a section/type column."""
    tables = [t for p in pages for t in p.tables]
    rows = [r for t in tables for r in t["rows"] if r["kind"] == "item"]
    section_col = None
    if tables:
        for i, h in enumerate(tables[0]["header"]):
            if re.search(r"\b(section|type|category|nature)\b", h, re.I):
                section_col = i
                break
    by_section = Counter()
    if section_col is not None:
        for r in rows:
            cell = next((c["text"] for c in r["cells"] if c["col"] == section_col), "")
            by_section[cell or "(blank)"] += 1
    return {"tables": len(tables), "rows": len(rows), "columns": tables[0]["header"] if tables else [],
            "section_column": tables[0]["header"][section_col] if section_col is not None else None,
            "rows_by_section": dict(by_section),
            "table_ids": [t["id"] for t in tables]}
