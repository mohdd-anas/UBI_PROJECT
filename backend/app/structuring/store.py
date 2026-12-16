"""Persisting a StructuredDocument. Idempotent: everything this stage owns for the
document is deleted and re-inserted inside the runner's transaction, so a retry or a
re-run produces exactly the same rows (never duplicates)."""

import json
from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.structuring.result import Field, StructuredDocument
from app.structuring.structure import STRUCTURER_VERSION

TABLES = ["extraction_warnings", "line_items", "extracted_fields", "document_structures"]


def flat_fields(doc: StructuredDocument) -> list[tuple[str, int, Field]]:
    out: list[tuple[str, int, Field]] = []
    for name, f in doc.fields.items():
        if f:
            out.append((name, 0, f))
    for role, party in doc.parties.items():
        if party.name:
            out.append((f"{role}.name", 0, party.name))
        if party.gstin:
            out.append((f"{role}.gstin", 0, party.gstin))
        for key, f in party.extra.items():
            out.append((f"{role}.{key}", 0, f))
    if doc.subtotal:
        out.append(("totals.subtotal", 0, doc.subtotal))
    if doc.total:
        out.append(("totals.total", 0, doc.total))
    for kind, values in (("totals.tax", doc.taxes), ("totals.charge", doc.charges),
                         ("totals.page_subtotal", doc.page_subtotals)):
        out += [(kind, i, f) for i, f in enumerate(values)]
    return out


def _typed(value):
    if isinstance(value, Decimal):
        return format(value, "f"), value, None
    if isinstance(value, date):
        return value.isoformat(), None, value
    return (None if value is None else str(value)), None, None


def replace_structure(conn: Connection, doc, result: StructuredDocument, structure_ms: int) -> None:
    key = {"d": doc.id, "f": doc.firm_id, "c": doc.client_id}
    for table in TABLES:
        conn.execute(text(f"DELETE FROM {table} WHERE document_id = :d AND firm_id = :f AND client_id = :c"), key)

    payload = result.as_dict()
    needs_review = any(w.severity == "review" for w in result.warnings)
    conn.execute(
        text(
            "INSERT INTO document_structures (firm_id, client_id, document_id, document_type, type_confidence, "
            "line_item_count, warning_count, needs_review, result, structurer_version, structure_ms) "
            "VALUES (:f, :c, :d, :t, :conf, :n, :w, :r, CAST(:res AS JSONB), :v, :ms)"
        ),
        {**key, "t": result.document_type, "conf": result.classification["confidence"], "n": len(result.line_items),
         "w": len(result.warnings), "r": needs_review, "res": json.dumps(payload), "v": STRUCTURER_VERSION,
         "ms": structure_ms},
    )

    fields = []
    for name, ordinal, f in flat_fields(result):
        vt, vn, vd = _typed(f.value)
        ev = f.evidence
        fields.append({**key, "name": name, "o": ordinal, "vt": vt, "vn": vn, "vd": vd, "raw": f.raw,
                       "st": f.status, "m": f.method, "p": ev.page_no if ev else None,
                       "ids": ev.line_ids if ev else [], "bbox": list(ev.bbox) if ev and ev.bbox else None,
                       "src": ev.text if ev else None, "chk": json.dumps(f.checks) if f.checks else None})
    if fields:
        conn.execute(
            text(
                "INSERT INTO extracted_fields (firm_id, client_id, document_id, name, ordinal, value_text, "
                "value_numeric, value_date, raw, status, method, page_no, line_ids, bbox, source_text, checks) "
                "VALUES (:f, :c, :d, :name, :o, :vt, :vn, :vd, :raw, :st, :m, :p, :ids, :bbox, :src, "
                "CAST(:chk AS JSONB))"
            ),
            fields,
        )

    items = [
        {**key, "n": i.index, "p": i.page_no, "desc": i.description, "q": i.quantity, "uom": i.uom,
         "up": i.unit_price, "amt": i.amount, "sku": i.sku, "hsn": i.hsn, "tax": i.tax_rate, "st": i.status,
         "raw": json.dumps(i.raw_cells), "notes": json.dumps(i.notes), "src": i.source,
         "ids": i.evidence.line_ids, "bbox": list(i.evidence.bbox) if i.evidence.bbox else None}
        for i in result.line_items
    ]
    if items:
        conn.execute(
            text(
                "INSERT INTO line_items (firm_id, client_id, document_id, item_no, page_no, description, quantity, "
                "uom, unit_price, amount, sku, hsn, tax_rate, status, raw_cells, notes, source, line_ids, bbox) "
                "VALUES (:f, :c, :d, :n, :p, :desc, :q, :uom, :up, :amt, :sku, :hsn, :tax, :st, "
                "CAST(:raw AS JSONB), CAST(:notes AS JSONB), :src, :ids, :bbox)"
            ),
            items,
        )

    warnings = [
        {**key, "o": k, "code": w.code, "sev": w.severity, "msg": w.message, "chk": w.check, "calc": w.calculated,
         "disp": w.displayed, "diff": w.difference, "p": w.page_no,
         "ev": json.dumps([e.as_dict() for e in w.evidence])}
        for k, w in enumerate(result.warnings)
    ]
    if warnings:
        conn.execute(
            text(
                "INSERT INTO extraction_warnings (firm_id, client_id, document_id, ordinal, code, severity, message, "
                "check_type, calculated, displayed, difference, page_no, evidence) "
                "VALUES (:f, :c, :d, :o, :code, :sev, :msg, :chk, :calc, :disp, :diff, :p, CAST(:ev AS JSONB))"
            ),
            warnings,
        )
