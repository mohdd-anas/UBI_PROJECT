"""Explainable document classification from deterministic signals.

Signals (each recorded in the output):
  title words in the first rows of page 1 (strong), body keywords (weak),
  structure: a line-item table, total labels, clause numbering, long uniform tables.
Confidence: high = a title signal and a clear margin; medium = clear margin; low otherwise.
Filenames and folders are never used.
"""

import re
from dataclasses import dataclass, field

from app.structuring.page import Page

TYPES = ["invoice", "credit_note", "gst_registration", "agreement", "notice", "register", "other"]

TITLE = {
    "credit_note": re.compile(r"\bcredit\s+(note|memo)\b|\bdebit\s+note\b", re.I),
    "invoice": re.compile(r"\b(tax\s+)?invoice\b(?!\s+(register|list|summary|ledger|export))|\bbill\s+of\s+supply\b", re.I),
    "gst_registration": re.compile(r"\bregistration\b.*\b(record|certificate)\b|\b(gst|gstin)\b.*\bregistration\b", re.I),
    "agreement": re.compile(r"\b(agreement|contract)\b", re.I),
    "notice": re.compile(r"\bnotice\b", re.I),
    "register": re.compile(r"\b(register|ledger|export|statement\s+of\s+account)\b", re.I),
}
BODY = {
    "gst_registration": re.compile(r"\b(legal name|trade name|registrant|constitution|effective from)\b", re.I),
    "agreement": re.compile(r"\b(the parties agree|hereinafter|in witness whereof|term of this agreement)\b", re.I),
    "notice": re.compile(r"\b(this notice|hereby notified|incident)\b", re.I),
}
CLAUSE = re.compile(r"^\s*\d{1,2}\.\d{1,2}\s+\S", re.M)


@dataclass
class Classification:
    type: str
    confidence: str
    scores: dict
    signals: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"type": self.type, "confidence": self.confidence, "scores": self.scores, "signals": self.signals}


def classify(pages: list[Page], *, has_item_table: bool, has_total_label: bool) -> Classification:
    if not pages:
        return Classification("other", "low", {}, ["no pages"])
    title = " ".join(r.text for r in pages[0].rows[:4])
    body = "\n".join(r.text for p in pages[:3] for r in p.rows)
    scores = dict.fromkeys(TYPES, 0)
    signals: list[str] = []
    title_hit = set()

    for t, rx in TITLE.items():
        if t == "invoice" and "credit_note" in title_hit:
            continue  # credit/debit notes always mention the invoice they adjust
        if m := rx.search(title):
            scores[t] += 5
            title_hit.add(t)
            signals.append(f"title mentions '{m.group(0)}' -> {t}")
    for t, rx in BODY.items():
        n = len(rx.findall(body))
        if n:
            scores[t] += min(n, 3)
            signals.append(f"{n} body keyword(s) for {t}")
    if has_item_table:
        for t in ("invoice", "credit_note"):
            scores[t] += 2
        signals.append("line-item table (description/amount columns)")
    if has_total_label:
        for t in ("invoice", "credit_note"):
            scores[t] += 1
        signals.append("total / amount-due label")
    clauses = sum(len(CLAUSE.findall("\n".join(r.text for r in p.rows))) for p in pages)
    if clauses >= 10:
        scores["agreement"] += 2
        signals.append(f"{clauses} numbered clauses")
    longest = max((len(t["rows"]) for p in pages for t in p.tables), default=0)
    total_rows = sum(len(t["rows"]) for p in pages for t in p.tables)
    if total_rows >= 40 and not has_item_table:
        scores["register"] += 2
        signals.append(f"{total_rows} table rows without line-item columns (longest table {longest})")

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, top), (_, second) = ranked[0], ranked[1]
    if top == 0:
        return Classification("other", "low", scores, signals or ["no signals"])
    margin = top - second
    confidence = "high" if best in title_hit and margin >= 3 else "medium" if margin >= 2 else "low"
    return Classification(best, confidence, scores, signals)
