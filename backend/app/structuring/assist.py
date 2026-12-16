"""Validation of model-proposed fields against the cited source lines."""

import re
from decimal import Decimal, InvalidOperation

from app.extraction.layout import union
from app.llm.fields import FieldProvider
from app.structuring.page import Evidence, Page, worst
from app.structuring.result import Field, Warning
from app.structuring.values import find_date, parse_amount

ASSISTABLE = {"invoice_number", "invoice_date", "currency", "original_invoice_reference"}
MAX_LINES = 150


def _norm(t: str) -> str:
    return re.sub(r"[^0-9a-z]", "", t.lower())


def supported(name: str, value: str, text: str) -> bool:
    if not value or not text:
        return False
    if name.endswith("date"):
        d = find_date(value)[0]
        return d is not None and find_date(text)[0] == d
    try:
        num = Decimal(value.replace(",", ""))
        return any(parse_amount(tok) == num for tok in re.findall(r"-?[\d,]+(?:\.\d+)?", text))
    except InvalidOperation:
        pass
    return _norm(value) in _norm(text)


def candidate_lines(pages: list[Page]) -> list[dict]:
    out = []
    for page in pages:
        rows = page.rows if page.page_no == 1 else page.rows[-12:]
        for row in rows:
            for seg in row.segments:
                out.append({"id": seg.line_id, "page_no": page.page_no, "text": seg.text})
    seen, uniq = set(), []
    for line in out:
        key = (line["id"], line["text"])
        if key not in seen:
            seen.add(key)
            uniq.append(line)
    return uniq[:MAX_LINES]


def fill_missing(fields: dict, wanted: list[str], doc_type: str, pages: list[Page], provider: FieldProvider,
                 warnings: list[Warning]) -> None:
    wanted = [w for w in wanted if w in ASSISTABLE and fields.get(w) is None]
    if not wanted or not provider.available:
        return
    lines = candidate_lines(pages)
    by_id: dict[str, list] = {}
    for page in pages:
        for line in page.lines_by_id.values():
            by_id[line.id] = (page.page_no, line)
    try:
        proposals = provider.propose(doc_type, wanted, lines)
    except Exception as exc:  # provider failure never fails the document
        warnings.append(Warning("MODEL_ERROR", "info", f"field provider failed: {type(exc).__name__}"))
        return
    for p in proposals:
        if p.name not in wanted or fields.get(p.name) is not None:
            continue
        cited = [by_id[i] for i in p.line_ids if i in by_id]
        text = " ".join(line.text for _, line in cited)
        if not cited or not supported(p.name, p.value, text):
            warnings.append(Warning("MODEL_FIELD_UNSUPPORTED", "review",
                                    f"model proposed {p.name} = '{p.value}' but the cited lines "
                                    f"{p.line_ids} do not contain it; discarded"))
            continue
        value = p.value
        if p.name.endswith("date"):
            value = find_date(p.value)[0]
        page_no = cited[0][0]
        ev = Evidence(page_no, [line.id for _, line in cited], union(line.bbox for _, line in cited), text,
                      worst(line.status for _, line in cited))
        fields[p.name] = Field(value, p.value, "uncertain" if ev.status == "clear" else "needs_review",
                               "model_anchored", ev, label="model (validated against cited lines)")
        warnings.append(Warning("MODEL_FIELD_USED", "info",
                                f"{p.name} was found by the model and verified against line(s) {p.line_ids}",
                                evidence=[ev], page_no=page_no))
