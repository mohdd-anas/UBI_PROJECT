"""Structured extraction result. Serialised as the stable JSON contract
`practicedesk.structured/1` (see as_dict). Money and quantities are Decimal internally and
strings in JSON ("1240.00") so no float rounding can creep in. Missing = null, never 0."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.structuring.page import Evidence

SCHEMA = "practicedesk.structured/1"


def jsonable(v: Any):
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, date):
        return v.isoformat()
    return v


@dataclass
class Field:
    value: Any  # str | Decimal | date
    raw: str
    status: str  # clear | uncertain | needs_review
    method: str  # how it was found (label, table_cell, title, header_date, model_anchored, ...)
    evidence: Evidence | None
    label: str | None = None
    checks: dict | None = None
    alternatives: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"value": jsonable(self.value), "raw": self.raw, "status": self.status, "method": self.method,
                "label": self.label, "checks": self.checks, "alternatives": self.alternatives,
                "evidence": self.evidence.as_dict() if self.evidence else None}


PARTY_ROLES = ["seller", "bill_to", "ship_to", "manufacturer", "gst_registrant"]


@dataclass
class Party:
    name: Field | None = None
    gstin: Field | None = None
    extra: dict[str, Field] = field(default_factory=dict)  # e.g. trade_name, registration_number

    def as_dict(self) -> dict:
        return {"name": self.name.as_dict() if self.name else None,
                "gstin": self.gstin.as_dict() if self.gstin else None,
                **{k: v.as_dict() for k, v in self.extra.items()}}


@dataclass
class LineItem:
    index: int
    page_no: int
    description: str | None
    quantity: Decimal | None
    uom: str | None
    unit_price: Decimal | None
    amount: Decimal | None
    sku: str | None
    hsn: str | None
    tax_rate: Decimal | None
    status: str
    raw_cells: dict[str, str]
    evidence: Evidence
    source: str  # Phase 3 table id, or "rows" (columns read from a header row)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"index": self.index, "page_no": self.page_no, "description": self.description,
                "quantity": jsonable(self.quantity), "uom": self.uom, "unit_price": jsonable(self.unit_price),
                "amount": jsonable(self.amount), "sku": self.sku, "hsn": self.hsn,
                "tax_rate": jsonable(self.tax_rate), "status": self.status, "raw_cells": self.raw_cells,
                "source": self.source, "notes": self.notes, "evidence": self.evidence.as_dict()}


@dataclass
class Warning:
    code: str
    severity: str  # info | warning | review
    message: str
    check: str | None = None
    calculated: Decimal | None = None
    displayed: Decimal | None = None
    difference: Decimal | None = None
    evidence: list[Evidence] = field(default_factory=list)
    page_no: int | None = None

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message, "check": self.check,
                "calculated": jsonable(self.calculated), "displayed": jsonable(self.displayed),
                "difference": jsonable(self.difference), "page_no": self.page_no,
                "evidence": [e.as_dict() for e in self.evidence]}


@dataclass
class Check:
    type: str
    status: str  # ok | mismatch | skipped
    calculated: Decimal | None = None
    displayed: Decimal | None = None
    difference: Decimal | None = None
    detail: str = ""

    def as_dict(self) -> dict:
        return {"type": self.type, "status": self.status, "calculated": jsonable(self.calculated),
                "displayed": jsonable(self.displayed), "difference": jsonable(self.difference), "detail": self.detail}


INVOICE_FIELDS = ["invoice_number", "invoice_date", "currency", "original_invoice_reference", "purchase_order"]


@dataclass
class StructuredDocument:
    classification: dict
    fields: dict[str, Field | None] = field(default_factory=dict)
    parties: dict[str, Party] = field(default_factory=dict)
    line_items: list[LineItem] = field(default_factory=list)
    subtotal: Field | None = None
    taxes: list[Field] = field(default_factory=list)
    charges: list[Field] = field(default_factory=list)
    total: Field | None = None
    page_subtotals: list[Field] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    warnings: list[Warning] = field(default_factory=list)
    register: dict | None = None
    provider: dict = field(default_factory=dict)

    @property
    def document_type(self) -> str:
        return self.classification["type"]

    def tax_total(self) -> Decimal | None:
        vals = [t.value for t in self.taxes if t.value is not None]
        return sum(vals, Decimal(0)) if vals else None

    def as_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "document_type": self.classification,
            "fields": {k: (v.as_dict() if v else None) for k, v in self.fields.items()},
            "parties": {k: p.as_dict() for k, p in self.parties.items()},
            "line_items": [i.as_dict() for i in self.line_items],
            "totals": {
                "subtotal": self.subtotal.as_dict() if self.subtotal else None,
                "taxes": [t.as_dict() for t in self.taxes],
                "tax_total": jsonable(self.tax_total()),
                "charges": [c.as_dict() for c in self.charges],
                "total": self.total.as_dict() if self.total else None,
                "page_subtotals": [p.as_dict() for p in self.page_subtotals],
            },
            "reconciliation": [c.as_dict() for c in self.checks],
            "warnings": [w.as_dict() for w in self.warnings],
            "register": self.register,
            "provider": self.provider,
        }
