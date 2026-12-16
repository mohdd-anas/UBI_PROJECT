"""Displayed totals, taxes, charges and page subtotals, read from labelled amounts.

A label must START a segment (so prose like "do not use the page subtotal as the invoice
total" is ignored); the amount is the first number after the label in the same segment, or
the next segment(s) of the row (table summary rows, OCR rows). Segments belonging to line
items are skipped.
"""

import re
from decimal import Decimal

from app.structuring.page import Page
from app.structuring.result import Field, StructuredDocument, Warning
from app.structuring.values import parse_amount

LABELS = [  # order matters: most specific first
    ("page_subtotal", re.compile(r"^\W*(page\s+sub[\s-]?total|carried\s+forward|c/f)\b", re.I)),
    ("subtotal", re.compile(r"^\W*(sub[\s-]?total|net\s+taxable\s+(value|amount)|taxable\s+(value|amount)|"
                            r"net\s+amount|net\s+total|total\s+before\s+tax|total\s+taxable)\b", re.I)),
    ("total", re.compile(r"^\W*(grand\s+total|amount\s+(due|payable)|total\s+(amount|due|payable|invoice\s+value)|"
                         r"invoice\s+(total|value)|balance\s+(due|payable)|net\s+payable|printed\s+total|"
                         r"credit\s+total|debit\s+total|total)\b", re.I)),
    ("tax", re.compile(r"^\W*(igst|cgst|sgst|utgst|gst|vat|tax(?!able)|cess)\b(?!\s+invoice)", re.I)),
    ("charge", re.compile(r"^\W*(handling|freight|shipping|delivery\s+charges?|packing|packaging|insurance|"
                          r"discount|round(ed|ing)?[\s-]?off|other\s+charges?|carriage)\b", re.I)),
]
GENERIC_TOTAL = re.compile(r"^\W*total\b", re.I)
# A whole number token (digits, grouping commas, decimals, optional sign/parentheses) and
# whatever follows it, so percentages ("18%") are recognised and skipped as a unit.
NUMBER_TOKEN = re.compile(r"(?<![\w/.-])\(?-?\s?\d[\d,]*(?:\.\d+)?\)?(?![\w/-])(\s*%)?")
# identifiers such as "TI-3" or "INV/22" are not amounts: a number glued to letters is skipped


def _first_amount(text: str) -> tuple[Decimal | None, str]:
    for m in NUMBER_TOKEN.finditer(text):
        if m.group(1):  # a rate, not an amount
            continue
        tok = m.group(0).strip()
        v = parse_amount(tok)
        if v is not None:
            return v, tok
    return None, ""


def find_totals(pages: list[Page], item_lines: set[str], doc: StructuredDocument) -> None:
    found: dict[str, list[Field]] = {k: [] for k, _ in LABELS}
    for page in pages:
        for row in page.rows:
            for i, seg in enumerate(row.segments):
                if seg.line_id in item_lines:
                    continue
                kind = next((k for k, rx in LABELS if rx.match(seg.text)), None)
                if not kind:
                    continue
                m = next(rx for k, rx in LABELS if k == kind).match(seg.text)
                value, tok = _first_amount(seg.text[m.end():])
                used = [seg]
                if value is None:
                    for nxt in row.segments[i + 1:]:
                        value, tok = _first_amount(nxt.text)
                        used.append(nxt)
                        if value is not None:
                            break
                if value is None:
                    continue
                ev = row.evidence(used)
                status = {"illegible": "needs_review", "uncertain": "needs_review"}.get(ev.status, ev.status)
                label = seg.text[: m.end()].strip(" :")
                found[kind].append(Field(value, tok, status, "label_amount", ev, label=label))

    doc.page_subtotals = found["page_subtotal"]
    doc.taxes = found["tax"]
    doc.charges = found["charge"]
    if found["subtotal"]:
        doc.subtotal = found["subtotal"][-1]
    totals = found["total"]
    if totals:
        specific = [t for t in totals if not GENERIC_TOTAL.match(t.label or "")] or totals
        chosen = specific[-1]  # the last specific total printed (final summary)
        values = {t.value for t in specific}
        if len(values) > 1:
            chosen.status = "needs_review"
            chosen.alternatives = [{"value": format(t.value, "f"), "label": t.label, "evidence": t.evidence.as_dict()}
                                   for t in specific if t is not chosen]
            doc.warnings.append(Warning("CONFLICTING_TOTALS", "review",
                                        f"{len(values)} different totals are printed; the last one is shown",
                                        evidence=[t.evidence for t in specific]))
        doc.total = chosen
