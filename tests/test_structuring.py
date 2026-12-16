"""Phase 4 structuring, without the database: value parsing, GSTIN checks, classification,
fields, parties, line items, totals, reconciliation, evidence and the model-assist guard.
Every document here is generated, so nothing depends on the UBI fixtures."""

from datetime import date
from decimal import Decimal

import pytest

from app.llm.fields import FieldProposal
from app.structuring import gstin
from app.structuring.items import header_roles, is_item_table
from app.structuring.values import find_date, parse_amount, parse_quantity
from tests import synthetic as S

D = Decimal


def run(data: bytes, provider=None):
    return S.structure_bytes(data, provider=provider)


def checks(doc) -> dict:
    return {c.type: c for c in doc.checks}


def codes(doc) -> list[str]:
    return [w.code for w in doc.warnings]


# ------------------------------------------------------------------ values: missing is not zero


@pytest.mark.parametrize("text, expected", [
    ("1,240.00", D("1240.00")), ("INR 3,250.00", D("3250.00")), ("₹ 99", D("99")), ("-94.00", D("-94.00")),
    ("(1,782.00)", D("-1782.00")), ("1,23,456.50", D("123456.50")), ("0.00", D("0.00")), ("0", D("0")),
])
def test_parse_amount_exact_decimal(text, expected):
    v = parse_amount(text)
    assert isinstance(v, Decimal) and v == expected


@pytest.mark.parametrize("text", [None, "", "   ", "—", "TEA", "N/A", "12,34,5", "1.2.3"])
def test_missing_or_unreadable_amount_is_none_not_zero(text):
    assert parse_amount(text) is None


def test_quantity_with_unit_and_unreadable_quantity():
    assert parse_quantity("45 KG") == (D("45"), "KG")
    assert parse_quantity("3EA") == (D("3"), "EA")
    assert parse_quantity("0") == (D("0"), None)
    assert parse_quantity("TEA") == (None, None)  # a handwritten digit OCR'd as letters: not guessed
    assert parse_quantity("") == (None, None)


def test_dates():
    assert find_date("Invoice date: 14 March 2026")[0] == date(2026, 3, 14)
    assert find_date("NST-441 | 02 DEC 2026 | INR")[0] == date(2026, 12, 2)
    assert find_date("Issued 2026-11-30")[0] == date(2026, 11, 30)
    d, _, ambiguous = find_date("05/11/2026")
    assert d == date(2026, 11, 5) and ambiguous  # day-first, but reported as ambiguous
    assert find_date("25/11/2026")[2] is False  # 25 cannot be a month
    assert find_date("no date here")[0] is None


# ------------------------------------------------------------------ GSTIN: validate, never correct


def test_valid_gstin_with_checksum():
    c = gstin.check("27AAPFU0939F1ZV")
    assert c.shape_ok and c.checksum_ok and not c.problems


@pytest.mark.parametrize("raw, position, pair", [
    ("O5DEMOX0205T1ZX", 1, "'O' and '0'"),   # letter O where the state code digit belongs
    ("05DEMOX02O5T1ZX", 10, "'O' and '0'"),
    ("05DEMOXI205T1ZX", 8, "'I' and '1'"),   # letter I inside the PAN digits
    ("05DEM0X0205T1ZX", 6, "'0' and 'O'"),   # digit 0 where a PAN letter belongs
    ("S5DEMOX0205T1ZX", 1, "'S' and '5'"),
    ("05DEMOX0205T1ZX".replace("0205", "02S5"), 10, "'S' and '5'"),
])
def test_ocr_confusions_are_flagged_with_position_not_corrected(raw, position, pair):
    c = gstin.check(raw)
    assert not c.shape_ok
    assert any(p.startswith(f"position {position}:") and pair in p for p in c.problems), c.problems
    assert c.raw == raw  # the value is never rewritten


def test_gstin_length_and_state_code():
    assert "expected 15 characters" in gstin.check("DEMO-BUYER-RM-071").problems[0]
    assert any("state code 45" in p for p in gstin.check("45DEMOX0205T1ZX").problems)


def test_gstin_field_keeps_raw_ocr_value_and_needs_review():
    """The rotated-JPEG case: 'OSDEMOX0205T1ZX' must stay exactly as read, needs_review,
    with a warning; no '05DEMOX0205T1ZX' is manufactured."""
    pdf = S.party_block_invoice(None, seller_gstin="OSDEMOX0205T1ZX")
    doc = run(pdf)
    g = doc.parties["seller"].gstin
    assert g.value == "OSDEMOX0205T1ZX" and g.status == "needs_review"
    assert g.alternatives == []
    w = next(w for w in doc.warnings if w.code == "GSTIN_INVALID_FORMAT")
    assert "OSDEMOX0205T1ZX" in w.message and "not corrected" in w.message
    assert "05DEMOX0205T1ZX" not in str(doc.as_dict())


# ------------------------------------------------------------------ classification


@pytest.mark.parametrize("title, expected", [
    ("TAX INVOICE", "invoice"), ("CREDIT NOTE", "credit_note"), ("GST Registration Record", "gst_registration"),
    ("Master Services Agreement", "agreement"), ("Notice of service interruption", "notice"),
    ("Purchase register export", "register"),
])
def test_classification_from_title(title, expected):
    doc = run(S.digital_pdf([[(72, 80, title), (72, 120, "Some body text for the page.")]]))
    assert doc.document_type == expected
    assert any("title" in s for s in doc.classification["signals"])


def test_classification_unknown_is_other_low():
    doc = run(S.digital_pdf([[(72, 80, "Meeting minutes"), (72, 110, "We discussed the roadmap.")]]))
    assert doc.classification["type"] == "other" and doc.classification["confidence"] == "low"


def test_classification_ignores_filename():
    """There is no filename input at all: structure_document only sees page layouts."""
    import inspect

    from app.structuring.structure import structure_document

    assert list(inspect.signature(structure_document).parameters) == ["page_rows", "provider"]


# ------------------------------------------------------------------ header synonyms / table detection


def test_header_synonyms():
    roles = header_roles(["Particulars", "Quantity", "Unit Price", "Taxable Value"])
    assert roles == {0: "description", 1: "quantity", 2: "unit_price", 3: "amount"}
    roles = header_roles(["Item", "Qty", "Price", "Value"])
    assert set(roles.values()) == {"description", "quantity", "unit_price", "amount"}
    roles = header_roles(["SKU", "Description of goods", "HSN", "Qty/UOM", "Rate INR", "GST", "Taxable INR"])
    assert roles == {0: "sku", 1: "description", 2: "hsn", 3: "quantity", 4: "unit_price", 5: "tax_rate", 6: "amount"}
    assert not is_item_table(header_roles(["Name: Juniper", "Accounts ref: X"]))  # labels are not headers
    assert not is_item_table(header_roles(["Code", "Evidence item", "Status"]))  # no amount column


# ------------------------------------------------------------------ synthetic invoices


def test_synthetic_invoice_fields_items_and_evidence():
    doc = run(S.digital_pdf([S.INVOICE_LINES]))
    f = doc.fields
    assert doc.document_type == "invoice"
    assert f["invoice_number"].value == "SYN-7781" and f["invoice_date"].value == date(2026, 3, 14)
    assert f["currency"].value == "INR"
    assert doc.parties["bill_to"].name.value == "Example Buyer Pvt"
    seller = doc.parties["seller"].name
    assert seller.value == "SAMPLE TRADING HOUSE" and seller.status == "uncertain" and seller.method == "letterhead"
    assert [(i.description, i.quantity, i.unit_price, i.amount) for i in doc.line_items] == [
        ("Copper wire coil", D(12), D("150.00"), D("1800.00")),
        ("Brass fittings set", D(4), D("275.00"), D("1100.00")),
        ("Insulation tape", D(30), D("20.00"), D("600.00")),
    ]
    assert doc.total.value == D("3500.00") and checks(doc)["total"].status == "ok"


def test_evidence_anchors_point_at_the_value_on_its_page():
    data = S.digital_pdf([S.INVOICE_LINES])
    from app.extraction.pipeline import extract_document

    line_ids = {l.id for p in extract_document("application/pdf", data).pages for l in p.lines}
    doc = run(data)
    anchored = [f for f in doc.fields.values() if f] + [doc.total, doc.parties["bill_to"].name]
    for f in anchored:
        ev = f.evidence
        assert ev.page_no == 1 and ev.line_ids and set(ev.line_ids) <= line_ids
        assert all(0 <= v <= 1 for v in ev.bbox) and ev.bbox[0] < ev.bbox[2] and ev.bbox[1] < ev.bbox[3]
        assert f.raw.replace(",", "") in ev.text.replace(",", "")
    for i in doc.line_items:
        assert set(i.evidence.line_ids) <= line_ids and i.raw_cells["amount"] in i.evidence.text


def test_reordered_columns_and_unusual_label_placement():
    """Amount first, rate before quantity; number and date printed bottom-right with
    unusual labels ('Bill No.', 'Dated'), currency only as a code next to amounts."""
    pdf = S.invoice_pdf(
        [(50, 50, "Orchid Lab Supplies"), (50, 70, "Plot 4, Industrial Area")],
        ["Value", "Rate", "Qty", "Particulars"],
        [["450.00", "90.00", "5", "Pipette tips box"], ["1,200.00", "600.00", "2", "Glass beakers set"]],
        after=[(50, 30, "Amount payable USD 1,650.00"), (380, 120, "Bill No. : OLS/88/26"), (380, 140, "Dated 21 Nov 2026")],
        table_y=120,
    )
    doc = run(pdf)
    assert doc.document_type == "invoice"
    assert doc.fields["invoice_number"].value == "OLS/88/26"
    assert doc.fields["invoice_date"].value == date(2026, 11, 21)
    assert doc.fields["currency"].value == "USD"
    assert [(i.description, i.quantity, i.unit_price, i.amount) for i in doc.line_items] == [
        ("Pipette tips box", D(5), D("90.00"), D("450.00")), ("Glass beakers set", D(2), D("600.00"), D("1200.00"))]
    assert doc.total.value == D("1650.00") and checks(doc)["total"].status == "ok"


def test_missing_optional_fields_and_missing_values_stay_none():
    """No date, no currency, a service line with no quantity or rate, and no total."""
    pdf = S.invoice_pdf(
        [(50, 50, "Invoice # Q-17")],
        ["Description", "Qty", "Rate", "Amount"],
        [["Consulting retainer", "", "", "2,000.00"], ["Site visit", "1", "500.00", "500.00"]],
    )
    doc = run(pdf)
    assert doc.fields["invoice_number"].value == "Q-17"
    assert doc.fields["invoice_date"] is None and doc.fields["currency"] is None
    first = doc.line_items[0]
    assert first.quantity is None and first.unit_price is None and first.amount == D("2000.00")
    assert doc.total is None and doc.subtotal is None
    assert {"FIELD_MISSING", "TOTAL_MISSING"} <= set(codes(doc))
    assert "total" not in checks(doc)  # nothing to reconcile against: skipped, not assumed 0
    out = doc.as_dict()
    assert out["line_items"][0]["quantity"] is None and out["totals"]["total"] is None


def test_genuine_printed_zero_stays_zero():
    pdf = S.invoice_pdf(
        [(50, 50, "INVOICE INV-0"), (50, 70, "Date: 2026-10-01"), (50, 90, "Currency: INR")],
        ["Description", "Qty", "Rate", "Amount"],
        [["Free sample kit", "1", "0.00", "0.00"], ["Cable", "2", "50.00", "100.00"]],
        summary_rows=[["", "", "Freight", "0.00"], ["", "", "Total", "100.00"]],
    )
    doc = run(pdf)
    free = doc.line_items[0]
    assert free.unit_price == D("0.00") and free.amount == D("0.00") and free.amount is not None
    assert [c.value for c in doc.charges] == [D("0.00")]
    assert doc.total.value == D("100.00") and checks(doc)["total"].status == "ok"
    assert doc.as_dict()["line_items"][0]["amount"] == "0.00"


def test_summary_rows_are_not_line_items_and_multi_page_table_continues():
    """A table split over 3 pages with its header repeated, subtotal/tax/total rows inside
    the grid on the last page. Only real rows become items, in page order."""
    header = ["Item code", "Description", "Qty", "Unit price", "Amount"]
    pages = [[[f"C-{p}{i}", f"Part {p}-{i}", "2", "10.00", "20.00"] for i in range(1, 9)] for p in range(1, 4)]
    footer = [["", "Sub total", "", "", "480.00"], ["", "IGST 18%", "", "", "86.40"], ["", "Grand total", "", "", "566.40"]]
    pdf = S.ruled_table_pdf(header, pages, footer_rows=footer, title="TAX INVOICE TI-3")
    doc = run(pdf)
    assert len(doc.line_items) == 24
    assert [i.page_no for i in doc.line_items] == [1] * 8 + [2] * 8 + [3] * 8
    assert [i.index for i in doc.line_items] == list(range(1, 25))
    assert not any("total" in (i.description or "").lower() or "igst" in (i.description or "").lower()
                   for i in doc.line_items)
    assert doc.subtotal.value == D("480.00") and doc.tax_total() == D("86.40") and doc.total.value == D("566.40")
    c = checks(doc)
    assert c["rows_vs_subtotal"].status == "ok" and c["total"].status == "ok"


def test_charge_row_inside_grid_is_a_charge_not_an_item():
    pdf = S.invoice_pdf(
        [(50, 50, "Invoice INV-5"), (50, 70, "Date: 2026-01-02")],
        ["Description", "Qty", "Unit price", "Amount"],
        [["Labels", "3", "10.00", "30.00"]],
        summary_rows=[["", "", "Subtotal", "30.00"], ["", "", "Handling: INR 5.00", ""], ["", "", "Amount due", "35.00"]],
    )
    doc = run(pdf)
    assert len(doc.line_items) == 1
    assert [(c.label, c.value) for c in doc.charges] == [("Handling", D("5.00"))]
    assert checks(doc)["total"].status == "ok"


# ------------------------------------------------------------------ reconciliation


def test_reconciliation_reports_mismatches_without_changing_values():
    pdf = S.invoice_pdf(
        [(50, 50, "INVOICE R-1"), (50, 70, "Date: 2026-02-02")],
        ["Description", "Qty", "Rate", "Amount"],
        [["Widget", "3", "10.00", "31.00"], ["Gadget", "1", "5.00", "5.00"]],
        summary_rows=[["", "", "Subtotal", "36.00"], ["", "", "GST", "3.60"], ["", "", "Total", "40.00"]],
    )
    doc = run(pdf)
    line = next(w for w in doc.warnings if w.code == "LINE_AMOUNT_MISMATCH")
    assert (line.calculated, line.displayed, line.difference) == (D("30.00"), D("31.00"), D("1.00"))
    assert checks(doc)["rows_vs_subtotal"].status == "ok"
    total = next(w for w in doc.warnings if w.code == "TOTAL_MISMATCH")
    assert (total.calculated, total.displayed, total.difference) == (D("39.60"), D("40.00"), D("0.40"))
    assert total.evidence and total.evidence[0].page_no == 1
    # values are reported exactly as printed
    assert doc.line_items[0].amount == D("31.00") and doc.total.value == D("40.00")


def test_reconciliation_skips_when_an_amount_is_unreadable():
    pdf = S.invoice_pdf(
        [(50, 50, "INVOICE R-2"), (50, 70, "Date: 2026-02-02")],
        ["Description", "Qty", "Rate", "Amount"],
        [["Widget", "3", "10.00", "30.00"], ["Gadget", "1", "5.00", "n/a"]],
        summary_rows=[["", "", "Subtotal", "35.00"]],
    )
    doc = run(pdf)
    assert doc.line_items[1].amount is None and doc.line_items[1].status == "needs_review"
    assert checks(doc)["rows_vs_subtotal"].status == "skipped"  # not computed as 30 + 0


def test_money_arithmetic_is_decimal_exact():
    pdf = S.invoice_pdf(
        [(50, 50, "INVOICE D-1"), (50, 70, "Date: 2026-02-02")],
        ["Description", "Qty", "Rate", "Amount"],
        [["A", "1", "0.10", "0.10"], ["B", "1", "0.20", "0.20"]],
        summary_rows=[["", "", "Total", "0.30"]],
    )
    doc = run(pdf)  # 0.1 + 0.2 != 0.3 in binary floating point
    assert checks(doc)["total"].status == "ok" and checks(doc)["total"].calculated == D("0.30")


# ------------------------------------------------------------------ credit notes


def test_credit_note_keeps_negative_values_and_original_reference():
    pdf = S.invoice_pdf(
        [(50, 50, "CREDIT NOTE"), (50, 70, "Credit note no: CN-204"), (300, 70, "Date: 2026-12-05"),
         (50, 90, "Original invoice: INV-981"), (300, 90, "Currency: INR")],
        ["Description", "Qty", "Unit price", "Amount"],
        [["Return: gloves", "-2", "-50.00", "-100.00"], ["Return: masks", "1", "(30.00)", "(30.00)"]],
        summary_rows=[["", "", "Net amount", "-130.00"], ["", "", "GST", "-23.40"], ["", "", "Total", "-153.40"]],
    )
    doc = run(pdf)
    assert doc.document_type == "credit_note"
    assert doc.fields["invoice_number"].value == "CN-204"
    assert doc.fields["original_invoice_reference"].value == "INV-981"
    assert [(i.quantity, i.unit_price, i.amount) for i in doc.line_items] == [
        (D(-2), D("-50.00"), D("-100.00")), (D(1), D("-30.00"), D("-30.00"))]
    assert doc.subtotal.value == D("-130.00") and doc.total.value == D("-153.40")
    assert checks(doc)["total"].status == "ok"


# ------------------------------------------------------------------ party separation


def test_seller_and_different_manufacturer_are_separate_and_gstin_not_copied():
    doc = run(S.party_block_invoice("Anvil Forge Works"))
    p = doc.parties
    assert p["seller"].name.value == "Harbour Tools Ltd" and p["seller"].gstin.value == "29ABCDE1234F1Z5"
    assert p["manufacturer"].name.value == "Anvil Forge Works" and p["manufacturer"].gstin is None
    assert p["bill_to"].gstin.value == "27PQRSX6789K1Z2"


def test_same_named_manufacturer_still_gets_no_seller_gstin():
    doc = run(S.party_block_invoice("Harbour Tools Ltd"))
    assert doc.parties["manufacturer"].name.value == "Harbour Tools Ltd"
    assert doc.parties["manufacturer"].gstin is None  # names match, but no GSTIN is printed for it


def test_no_manufacturer_printed_means_none_not_seller():
    doc = run(S.party_block_invoice(None))
    assert doc.parties["manufacturer"].name is None and doc.parties["manufacturer"].gstin is None


def test_manufacturer_gstin_only_from_its_own_label():
    doc = run(S.party_block_invoice("Anvil Forge Works", manufacturer_gstin="33ANVIL1234F1Z9"))
    assert doc.parties["manufacturer"].gstin.value == "33ANVIL1234F1Z9"
    assert doc.parties["seller"].gstin.value == "29ABCDE1234F1Z5"


def test_registration_document_has_only_a_registrant():
    doc = run(S.digital_pdf([[(72, 60, "GST Registration Record"), (72, 90, "Legal name: Anvil Forge Works"),
                              (72, 110, "Trade name: Anvil"), (72, 130, "GSTIN: 33ANVIL1234F1Z9"),
                              (72, 150, "Effective from: 01 April 2024")]]))
    assert doc.document_type == "gst_registration"
    r = doc.parties["gst_registrant"]
    assert r.name.value == "Anvil Forge Works" and r.gstin.value == "33ANVIL1234F1Z9"
    assert r.extra["effective_from"].value == date(2024, 4, 1)
    assert all(doc.parties[k].name is None and doc.parties[k].gstin is None
               for k in ("seller", "bill_to", "ship_to", "manufacturer"))
    assert doc.line_items == [] and doc.total is None


# ------------------------------------------------------------------ unfamiliar layout + model assist


def test_unfamiliar_credit_memo():
    doc = run(S.unfamiliar_invoice_pdf())
    assert doc.document_type == "credit_note"
    assert doc.fields["invoice_number"].value == "CM/2026/0042"
    assert doc.fields["invoice_date"].value == date(2026, 11, 30) and doc.fields["currency"].value == "EUR"
    assert [i.amount for i in doc.line_items] == [D("37.50"), D("76.00"), D("49.50"), D("14.00")]
    assert [(c.label, c.value) for c in doc.charges] == [("Discount", D("-5.00"))]
    # the memo prints 186.00, but 177.00 - 5.00 = 172.00: reported, not "fixed"
    t = checks(doc)["total"]
    assert (t.status, t.calculated, t.displayed) == ("mismatch", D("172.00"), D("186.00"))
    assert doc.total.value == D("186.00")


class StubProvider:
    name, available = "stub", True

    def __init__(self, proposals):
        self.proposals, self.calls = proposals, []

    def propose(self, document_type, wanted, lines):
        self.calls.append((document_type, wanted, lines))
        return self.proposals(lines)


def _no_number_invoice():
    return S.invoice_pdf([(50, 50, "INVOICE"), (50, 70, "Ref code ZX-44 issued 2026-05-05"), (50, 90, "Currency: INR")],
                         ["Description", "Qty", "Rate", "Amount"], [["Bolt", "1", "2.00", "2.00"]])


def test_model_field_accepted_only_when_cited_lines_contain_it():
    def propose(lines):
        line = next(l for l in lines if "ZX-44" in l["text"])
        return [FieldProposal("invoice_number", "ZX-44", [line["id"]])]

    provider = StubProvider(propose)
    doc = run(_no_number_invoice(), provider)
    f = doc.fields["invoice_number"]
    assert f.value == "ZX-44" and f.method == "model_anchored" and f.status == "uncertain"
    assert "ZX-44" in f.evidence.text
    assert "MODEL_FIELD_USED" in codes(doc)
    assert provider.calls and provider.calls[0][1] == ["invoice_number"]  # only the missing field is asked for


def test_model_field_rejected_when_unsupported_by_cited_lines():
    def propose(lines):
        other = next(l for l in lines if "Currency" in l["text"])
        return [FieldProposal("invoice_number", "ZX-45", [other["id"]]),  # not in the cited line
                FieldProposal("invoice_date", "2026-05-05", ["p9-l99"])]  # cites a line that does not exist

    doc = run(_no_number_invoice(), StubProvider(propose))
    assert doc.fields["invoice_number"] is None
    assert codes(doc).count("MODEL_FIELD_UNSUPPORTED") >= 1
    assert "FIELD_MISSING" in codes(doc)


def test_without_provider_structuring_still_works():
    doc = run(_no_number_invoice())  # default: no provider configured
    assert doc.provider == {"fields": "none", "available": False}
    assert doc.fields["invoice_number"] is None and "FIELD_MISSING" in codes(doc)
    assert len(doc.line_items) == 1


def test_provider_failure_does_not_fail_structuring():
    def boom(lines):
        raise RuntimeError("upstream 529")

    doc = run(_no_number_invoice(), StubProvider(boom))
    assert "MODEL_ERROR" in codes(doc) and doc.fields["invoice_number"] is None
