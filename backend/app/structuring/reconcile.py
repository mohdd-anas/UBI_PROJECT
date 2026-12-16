"""Arithmetic checks on what was printed. Decimal only. Values are NEVER changed to make
the arithmetic work; a mismatch becomes a warning with calculated, displayed and difference.
A check whose inputs are missing is skipped (missing is not zero)."""

from collections import defaultdict
from decimal import Decimal

from app.structuring.items import sum_amounts
from app.structuring.result import Check, StructuredDocument, Warning

CENT = Decimal("0.01")


def _q(v: Decimal) -> Decimal:
    return v.quantize(CENT)


def _differs(a: Decimal, b: Decimal) -> bool:
    return abs(_q(a) - _q(b)) > CENT / 2


def reconcile(doc: StructuredDocument) -> None:
    items = doc.line_items

    # 1. quantity x unit price vs line amount
    line_mismatch = 0
    complete = [i for i in items if None not in (i.quantity, i.unit_price, i.amount)]
    for i in complete:
        calc = i.quantity * i.unit_price
        if _differs(calc, i.amount):
            line_mismatch += 1
            doc.warnings.append(Warning(
                "LINE_AMOUNT_MISMATCH", "warning",
                f"item {i.index}: quantity {i.quantity} x unit price {i.unit_price} = {_q(calc)}, printed amount {i.amount}",
                check="line_amount", calculated=_q(calc), displayed=i.amount, difference=_q(i.amount - calc),
                evidence=[i.evidence], page_no=i.page_no))
    if items:
        doc.checks.append(Check("line_amounts", "mismatch" if line_mismatch else ("ok" if complete else "skipped"),
                                detail=f"{len(complete)} of {len(items)} items had quantity, unit price and amount; "
                                       f"{line_mismatch} mismatched"))

    rows_sum = sum_amounts(items)
    incomplete = bool(items) and rows_sum is None

    # 2. rows vs displayed subtotal / net
    if doc.subtotal is not None and items:
        if rows_sum is None:
            doc.checks.append(Check("rows_vs_subtotal", "skipped", displayed=doc.subtotal.value,
                                    detail="some line amounts are missing or unreadable"))
        else:
            _compare(doc, "rows_vs_subtotal", rows_sum, doc.subtotal.value, "ROWS_VS_SUBTOTAL_MISMATCH",
                     "sum of line amounts", doc.subtotal)

    # 3. (subtotal or rows) + taxes + charges vs displayed total
    if doc.total is not None:
        base, base_name = (doc.subtotal.value, "displayed subtotal") if doc.subtotal else (rows_sum, "sum of line amounts")
        if base is None:
            doc.checks.append(Check("total", "skipped", displayed=doc.total.value,
                                    detail="no subtotal and the line amounts are incomplete" if incomplete
                                    else "no subtotal or line items to add up"))
        else:
            tax = doc.tax_total() or Decimal(0)
            charges = sum((c.value for c in doc.charges), Decimal(0))
            calc = base + tax + charges
            parts = [f"{base_name} {base}"] + ([f"tax {tax}"] if doc.taxes else []) + \
                    [f"{c.label} {c.value}" for c in doc.charges]
            _compare(doc, "total", calc, doc.total.value, "TOTAL_MISMATCH", " + ".join(parts), doc.total)

    # 4. page subtotals vs that page's rows
    by_page = defaultdict(list)
    for i in items:
        by_page[i.page_no].append(i)
    for ps in doc.page_subtotals:
        page_items = by_page.get(ps.evidence.page_no, [])
        page_sum = sum_amounts(page_items)
        if page_sum is None:
            doc.checks.append(Check(f"page_{ps.evidence.page_no}_subtotal", "skipped", displayed=ps.value,
                                    detail="no complete line amounts on that page"))
        else:
            _compare(doc, f"page_{ps.evidence.page_no}_subtotal", page_sum, ps.value, "PAGE_SUBTOTAL_MISMATCH",
                     f"sum of page {ps.evidence.page_no} line amounts", ps)


def _compare(doc, name, calculated, displayed, code, how, field):
    if _differs(calculated, displayed):
        diff = _q(displayed - calculated)
        doc.checks.append(Check(name, "mismatch", _q(calculated), displayed, diff, how))
        doc.warnings.append(Warning(
            code, "review",
            f"{how} = {_q(calculated)}, but {displayed} is printed (difference {diff}). Values are reported as printed.",
            check=name, calculated=_q(calculated), displayed=displayed, difference=diff,
            evidence=[field.evidence], page_no=field.evidence.page_no))
    else:
        doc.checks.append(Check(name, "ok", _q(calculated), displayed, Decimal("0.00"), how))
