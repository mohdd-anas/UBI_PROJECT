"""Deterministic header fields and parties from labelled text.

Everything here works from generic accounting labels ("Invoice no", "Date", "GSTIN",
"Bill to", ...), never from positions or names of particular documents.
"""

import re

from app.structuring import gstin as gstin_mod
from app.structuring.page import Page, Row, Segment
from app.structuring.result import Field, Party, Warning
from app.structuring.values import currencies_in, find_date

LABEL_VALUE = re.compile(r"^\s*([A-Za-z][\w /&().#'’-]{0,45}?)\s*[:：]\s*(.*)$")
ID_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9/_.\-]*\d[A-Z0-9/_.\-]*", re.I)

NUMBER_LABEL = re.compile(
    r"^(tax\s+)?(invoice|inv|bill|credit\s+note|credit\s+memo|debit\s+note|memo|note|document|doc|voucher)"
    r"\s*(no|number|num|#|id)\b\.?", re.I)
NUMBER_EXCLUDE = re.compile(
    r"\b(po|purchase|order|dispatch|shipment|ack|delivery|challan|original|reference|ref|accounts|manifest"
    r"|series|registry|registration)\b", re.I)
TITLE_NUMBER = re.compile(
    r"^\s*(?:tax\s+)?(?:invoice|credit\s+(?:note|memo)|debit\s+note|bill)\b\s*(?:no\.?|number|#)?\s*[:#-]?\s*"
    r"([A-Z0-9][A-Z0-9/_.\-]*\d[A-Z0-9/_.\-]*)", re.I)
ORIGINAL_REF_LABEL = re.compile(r"original\s+(invoice|bill)|against\s+invoice|invoice\s+ref|ref(erence)?\.?\s+invoice", re.I)
PO_LABEL = re.compile(r"\b(po|purchase\s+order|order\s+no)\b", re.I)
DATE_LABEL = re.compile(
    r"\b(invoice\s+date|date\s+of\s+issue|issue\s+date|issued(\s+on)?|dated|document\s+date|bill\s+date|note\s+date|date)\b",
    re.I)
DATE_EXCLUDE = re.compile(r"\b(due|delivery|dispatch|po|order|effective|expiry|valid|period|from|to)\s+date\b|\bdue\b", re.I)

HEADINGS = [
    ("seller", re.compile(r"\b(supplier|seller|vendor|billed\s+from|bill\s+from|sold\s+by)\b", re.I)),
    ("bill_to", re.compile(r"\b(buyer|bill\s+to|billed\s+to|invoice\s+to|customer|sold\s+to)\b", re.I)),
    ("ship_to", re.compile(r"\b(ship\s+to|shipped\s+to|consignee|deliver(y)?\s+to)\b", re.I)),
    ("manufacturer", re.compile(r"\b(manufacturer|manufactured\s+by|producer)\b", re.I)),
]
NAME_LABEL = re.compile(r"^(legal\s+name|name|company(\s+name)?|business\s+name|firm\s+name)$", re.I)
GSTIN_LABEL = re.compile(r"\b(gstin|gst\s*(no|number|reg(istration)?)|gst\s+id)\b", re.I)
MANUFACTURER_LABEL = re.compile(r"^(manufacturer|manufactured\s+by|made\s+by|producer)$", re.I)
MANUFACTURER_GSTIN_LABEL = re.compile(r"^(manufacturer'?s?)\s+(gstin|gst)", re.I)


def label_value(seg: Segment) -> tuple[str, str] | None:
    m = LABEL_VALUE.match(seg.text)
    if not m:
        return None
    return m.group(1).strip(), m.group(2).strip()


def _field(value, raw, seg_or_row, method, label=None, status=None, segs=None) -> Field:
    ev = seg_or_row.evidence(segs) if isinstance(seg_or_row, Row) else seg_or_row.evidence()
    return Field(value, raw, _norm_status(status or ev.status), method, ev, label)


def _norm_status(s: str) -> str:
    return {"illegible": "needs_review"}.get(s, s)


def _pairs(pages: list[Page], first_page_only=False):
    """(page, row, segment, label, value) for every 'Label: value' segment; an empty value
    takes the next segment of the row (e.g. 'Invoice no:' | 'X-17')."""
    for page in pages[:1] if first_page_only else pages:
        for row in page.rows:
            for i, seg in enumerate(row.segments):
                lv = label_value(seg)
                if not lv:
                    continue
                label, value = lv
                if not value and i + 1 < len(row.segments):
                    value = row.segments[i + 1].text
                yield page, row, seg, label, value


# ------------------------------------------------------------------ identifiers, dates, currency


def invoice_number(pages: list[Page], doc_type: str) -> Field | None:
    candidates = []
    for page, row, seg, label, value in _pairs(pages):
        if NUMBER_LABEL.match(label) and not NUMBER_EXCLUDE.search(label):
            m = ID_TOKEN.search(value)
            if m:
                strong = bool(re.match(r"^(tax\s+)?(invoice|inv|bill|credit|debit|memo|note)", label, re.I))
                candidates.append((0 if strong else 1, page.page_no, _field(m.group(0), value, seg, "label", label)))
    if not candidates and pages:
        for row in pages[0].rows[:4]:
            for seg in row.segments:
                if m := TITLE_NUMBER.match(seg.text):
                    candidates.append((2, 1, _field(m.group(1), seg.text, seg, "title")))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))
    best = candidates[0][2]
    others = {c[2].value for c in candidates if c[0] == candidates[0][0]} - {best.value}
    if others:
        best.status = "needs_review"
        best.alternatives = [{"value": v} for v in sorted(others)]
    return best


def original_reference(pages: list[Page]) -> Field | None:
    for page, row, seg, label, value in _pairs(pages):
        if ORIGINAL_REF_LABEL.search(label) and (m := ID_TOKEN.search(value)):
            return _field(m.group(0), value, seg, "label", label)
    return None


def purchase_order(pages: list[Page]) -> Field | None:
    for page, row, seg, label, value in _pairs(pages):
        if PO_LABEL.search(label) and (m := ID_TOKEN.search(value)):
            return _field(m.group(0), value, seg, "label", label)
    return None


def document_date(pages: list[Page]) -> Field | None:
    if not pages:
        return None
    for page in pages:
        for row in page.rows:
            for seg in row.segments:
                m = DATE_LABEL.search(seg.text)
                if not m or DATE_EXCLUDE.search(seg.text):
                    continue
                d, matched, ambiguous = find_date(seg.text[m.end():])
                if d:
                    f = _field(d, matched, seg, "label", m.group(0))
                    if ambiguous:
                        f.status = "needs_review"
                        f.checks = {"ambiguous_day_month": True, "read_as": "day/month/year"}
                    return f
    # Unlabelled: a single date in the document's top rows (e.g. "NST-441 | 02 DEC 2026 | INR").
    found = []
    for row in pages[0].rows[:4]:
        for seg in row.segments:
            d, matched, ambiguous = find_date(seg.text)
            if d:
                found.append((d, matched, ambiguous, seg))
    if not found:
        return None
    d, matched, ambiguous, seg = found[0]
    f = _field(d, matched, seg, "header_date")
    if ambiguous or len({x[0] for x in found}) > 1:
        f.status = "needs_review"
    return f


def currency(pages: list[Page]) -> Field | None:
    for page, row, seg, label, value in _pairs(pages):
        if re.fullmatch(r"currency", label, re.I):
            codes = currencies_in(value.upper())
            if codes:
                return _field(codes[0], value, seg, "label", label)
    seen: dict[str, Segment] = {}
    for page in pages:
        for row in page.rows:
            for seg in row.segments:
                for code in currencies_in(seg.text):
                    seen.setdefault(code, seg)
    if not seen:
        return None
    code, seg = next(iter(seen.items()))
    f = _field(code, seg.text, seg, "code_in_text")
    if len(seen) > 1:
        f.status = "needs_review"
        f.alternatives = [{"value": c} for c in seen if c != code]
    return f


# ------------------------------------------------------------------ GSTIN


def gstin_field(value_text: str, seg: Segment, label: str) -> Field:
    """The printed GSTIN with its format checks. Never rewritten: a malformed value keeps its
    raw text and becomes needs_review."""
    m = re.search(r"[0-9A-Z]{15}", re.sub(r"\s", "", value_text).upper())
    raw = m.group(0) if m else value_text.strip()
    chk = gstin_mod.check(raw)
    f = _field(raw, value_text, seg, "label", label)
    f.checks = chk.as_dict()
    if not chk.shape_ok:
        f.status = "needs_review"
    return f


def gstin_warnings(f: Field, role: str, warnings: list[Warning]) -> None:
    if not f.checks["shape_ok"]:
        warnings.append(Warning(
            "GSTIN_INVALID_FORMAT", "review",
            f"{role} GSTIN '{f.value}' does not have a valid GSTIN format: {'; '.join(f.checks['problems'])}. "
            "Kept as printed; not corrected.", evidence=[f.evidence], page_no=f.evidence.page_no))
    elif f.checks["checksum_ok"] is False:
        warnings.append(Warning(
            "GSTIN_CHECKSUM_MISMATCH", "info",
            f"{role} GSTIN '{f.value}' has a valid format but its check character does not verify "
            "(sample/test identifier or misprint); verify before relying on it.",
            evidence=[f.evidence], page_no=f.evidence.page_no))


def choose_gstin(found: list[Field], warnings: list[Warning]) -> Field:
    """The first occurrence wins, unless it is malformed and the same field is printed again
    elsewhere (e.g. a repeated page header) in a well-formed, clearly-read form. Then that
    stronger evidence is used and the malformed reading kept as an alternative. Nothing is
    invented: the chosen value was printed and read on the page it cites."""
    first = found[0]
    if first.checks["shape_ok"]:
        return first
    good = [o for o in found[1:] if o.checks["shape_ok"] and o.status == "clear"]
    if len({o.value for o in good}) != 1:
        return first
    chosen = good[0]
    chosen.alternatives = [{"value": first.value, "status": first.status, "evidence": first.evidence.as_dict(),
                            "note": "malformed reading of the same field on another page"}]
    warnings.append(Warning(
        "GSTIN_CORROBORATED", "info",
        f"used the well-formed GSTIN printed on page {chosen.evidence.page_no} instead of the malformed "
        f"reading '{first.value}' on page {first.evidence.page_no}", evidence=[chosen.evidence, first.evidence]))
    return chosen


# ------------------------------------------------------------------ parties


def _heading_role(seg: Segment) -> str | None:
    if ":" in seg.text or len(seg.text) > 48:
        return None
    for role, rx in HEADINGS:
        if rx.search(seg.text):
            return role
    letters = [c for c in seg.text if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and not any(c.isdigit() for c in seg.text) and len(letters) >= 4:
        return "other"  # some other block heading (REFERENCE / DISPATCH, TERMS, ...): ends a block
    return None


def _looks_like_item_header(row: Row) -> bool:
    from app.structuring.items import header_roles

    roles = header_roles([s.text for s in row.segments])
    return "amount" in roles.values() and len(set(roles.values())) >= 3


def party_blocks(page: Page) -> dict[str, list[tuple[Row, list[Segment]]]]:
    """Find headed blocks (SELLER / BILL TO / SHIP TO / ...) laid out in columns and collect the
    segments under each heading, column by column, until the next heading row or table."""
    blocks: dict[str, list] = {}
    columns: list[tuple[float, float, str]] = []  # (x_from, x_to, role)
    for row in page.rows:
        roles = [(s, _heading_role(s)) for s in row.segments]
        if any(r for _, r in roles) and all(r for _, r in roles):  # a heading row
            heads = [(s.bbox[0], r) for s, r in roles]
            columns = [(x - 0.02, (heads[i + 1][0] - 0.02) if i + 1 < len(heads) else 1.01, r)
                       for i, (x, r) in enumerate(heads)]
            for _, _, r in columns:
                blocks.setdefault(r, [])
            continue
        if not columns:
            continue
        if any(s.table_id for s in row.segments) or _looks_like_item_header(row):
            columns = []
            continue
        for x_from, x_to, role in columns:
            segs = [s for s in row.segments if x_from <= s.bbox[0] < x_to]
            if segs and role != "other":
                blocks[role].append((row, segs))
    return blocks


def extract_parties(pages: list[Page], doc_type: str, warnings: list[Warning]) -> dict[str, Party]:
    parties = {r: Party() for r in ("seller", "bill_to", "ship_to", "manufacturer")}
    if not pages:
        return parties
    gstin_seen: dict[str, list[Field]] = {r: [] for r in parties}

    for page in pages:
        blocks = party_blocks(page)
        for role, entries in blocks.items():
            if role == "other":
                continue
            for idx, (row, segs) in enumerate(entries):
                for seg in segs:
                    lv = label_value(seg)
                    if lv:
                        label, value = lv
                        if MANUFACTURER_LABEL.match(label):
                            # A labelled manufacturer is its own party wherever it is printed.
                            if page.page_no == 1 and parties["manufacturer"].name is None and value:
                                parties["manufacturer"].name = _field(value, value, seg, "label", label)
                            continue
                        if MANUFACTURER_GSTIN_LABEL.match(label):
                            gstin_seen["manufacturer"].append(gstin_field(value, seg, label))
                            continue
                        if GSTIN_LABEL.search(label):
                            gstin_seen[role].append(gstin_field(value, seg, label))
                            continue
                        if NAME_LABEL.match(label) and page.page_no == 1 and parties[role].name is None and value:
                            parties[role].name = _field(value, value, seg, "label", label)
                    elif idx == 0 and page.page_no == 1 and parties[role].name is None:
                        # First unlabelled line under the heading is the name (common layout).
                        if not any(ch.isdigit() for ch in seg.text[:3]):
                            parties[role].name = _field(seg.text, seg.text, seg, "first_line_of_block")

    # Inline labels anywhere outside blocks: "Bill to: X", "Seller: Y", "Supplier GSTIN: Z".
    for page, row, seg, label, value in _pairs(pages):
        role = next((r for r, rx in HEADINGS if rx.search(label)), None)
        if not role or not value:
            continue
        if GSTIN_LABEL.search(label):
            if not gstin_seen[role]:
                gstin_seen[role].append(gstin_field(value, seg, label))
        elif role == "manufacturer":
            if parties["manufacturer"].name is None and MANUFACTURER_LABEL.match(label):
                parties["manufacturer"].name = _field(value, value, seg, "label", label)
        elif parties[role].name is None and len(label) <= 24 and not NAME_LABEL.match(label):
            parties[role].name = _field(value, value, seg, "label", label)

    # GSTIN per party: chosen across pages, warnings recorded once.
    for role, found in gstin_seen.items():
        if found:
            parties[role].gstin = choose_gstin(found, warnings)
            gstin_warnings(parties[role].gstin, role.replace("_", " "), warnings)

    if parties["seller"].name is None:
        guess = _seller_from_letterhead(pages[0])
        if guess:
            parties["seller"].name = guess
    return parties


def _seller_from_letterhead(page: Page) -> Field | None:
    """No 'Seller/Supplier' label: the first plain name line at the top of page 1 (not the
    document title, not a label, no digits) is taken as the issuer, marked uncertain because
    nothing on the page labels it."""
    for row in page.rows[:3]:
        for seg in row.segments:
            t = seg.text.strip()
            if ":" in t or any(ch.isdigit() for ch in t) or len(t) < 3 or len(t) > 60:
                continue
            if re.search(r"\b(invoice|credit|debit|memo|note|bill|receipt|statement|challan|original|copy)\b", t, re.I):
                continue
            if sum(ch.isalpha() for ch in t) < 3:
                continue
            return _field(t, t, seg, "letterhead", status="uncertain")
    return None


def registrant(pages: list[Page], warnings: list[Warning]) -> Party:
    """GST registration documents: the registrant's own identity, kept apart from any seller."""
    p = Party()
    for page, row, seg, label, value in _pairs(pages):
        if not value:
            continue
        if re.fullmatch(r"legal\s+name(\s+of\s+business)?", label, re.I) and p.name is None:
            p.name = _field(value, value, seg, "label", label)
        elif re.fullmatch(r"trade\s+name", label, re.I) and "trade_name" not in p.extra:
            p.extra["trade_name"] = _field(value, value, seg, "label", label)
        elif GSTIN_LABEL.search(label) and p.gstin is None:
            p.gstin = gstin_field(value, seg, label)
            gstin_warnings(p.gstin, "registrant", warnings)
        elif re.search(r"\b(registration|registry)\s+(no|number)\b", label, re.I) and "registration_number" not in p.extra:
            p.extra["registration_number"] = _field(value, value, seg, "label", label)
        elif re.fullmatch(r"effective\s+(from|date)", label, re.I) and "effective_from" not in p.extra:
            d, matched, _ = find_date(value)
            if d:
                p.extra["effective_from"] = _field(d, value, seg, "label", label)
    return p

