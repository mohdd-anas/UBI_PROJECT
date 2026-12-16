"""Phase 4 structuring on the supplied UBI demo fixtures (skipped when they are absent; they
are not committed). Expected values live ONLY in this test file, never in app code: the
structurer has no knowledge of these documents, their names or their layouts."""

import json
from datetime import date
from decimal import Decimal
from functools import cache

import pytest

from app.structuring.structure import structure_document
from tests.test_fixture_extraction import FIXTURES, extract

pytestmark = pytest.mark.skipif(not FIXTURES.is_dir(), reason="supplied fixtures not present (set FIXTURES_DIR)")
D = Decimal


@cache
def structured(relpath: str):
    rows = [{"page_no": p.page_no, "method": p.method, "width": p.width, "height": p.height,
             "layout": json.loads(json.dumps({**p.layout_json(), "quality": p.quality}, default=float))}
            for p in extract(relpath).pages]
    return structure_document(rows)


def check(doc, name):
    return next(c for c in doc.checks if c.type == name)


def codes(doc):
    return [w.code for w in doc.warnings]


# A. Juniper steel invoice ---------------------------------------------------------------


def test_A_steel_invoice_multi_page_items_and_totals():
    doc = structured("01_Juniper_Transit/01_steel_tax_invoice.pdf")
    assert doc.document_type == "invoice"
    f = doc.fields
    assert f["invoice_number"].value == "NST-441"  # not the dispatch / ack / delivery references
    assert f["invoice_number"].label.lower().startswith("document no")
    assert f["invoice_date"].value == date(2026, 12, 2) and f["currency"].value == "INR"
    assert doc.parties["seller"].name.value == "Northforge Steelworks"
    items = doc.line_items
    assert len(items) == 30 and [i.page_no for i in items].count(2) == 14  # table continues onto page 2
    assert items[0].sku == "NST-001" and items[-1].sku == "NST-030"
    assert (items[0].quantity, items[0].uom, items[0].unit_price, items[0].amount) == (D(45), "KG", D("94.00"), D("4230.00"))
    # the page-1 subtotal is a page subtotal, not the invoice total
    assert [p.value for p in doc.page_subtotals] == [D("55613.00")]
    assert doc.subtotal.value == D("95260.00") and doc.total.value == D("112406.80")
    assert doc.total.evidence.page_no == 2
    assert check(doc, "rows_vs_subtotal").status == "ok" and check(doc, "total").status == "ok"
    assert check(doc, "page_1_subtotal").status == "ok"


# B. Juniper timber scan -----------------------------------------------------------------


def test_B_timber_scan_reports_the_75_gap_and_keeps_handwriting_flagged():
    doc = structured("01_Juniper_Transit/02_timber_handwritten_scan.pdf")
    assert doc.document_type == "invoice"
    assert doc.parties["seller"].name.value == "Cedarline Timber Company"
    assert doc.total.value == D("273877.48")  # displayed total preserved as printed
    assert doc.subtotal.value == D("232036.00") and doc.tax_total() == D("41766.48")
    t = check(doc, "total")
    assert (t.status, t.calculated, t.displayed, t.difference) == ("mismatch", D("273802.48"), D("273877.48"), D("75.00"))
    w = next(w for w in doc.warnings if w.code == "TOTAL_MISMATCH")
    assert w.difference == D("75.00") and w.evidence[0].page_no == 2
    assert len(doc.line_items) >= 20
    review = [i for i in doc.line_items if i.status == "needs_review"]
    assert review and "ITEMS_NEED_REVIEW" in codes(doc)  # handwritten cells are not presented as certain
    assert all(i.quantity is None for i in doc.line_items if any("unreadable" in n for n in i.notes))


# C/D. Seller vs manufacturer ------------------------------------------------------------


@pytest.mark.parametrize("path, seller, gstin, manufacturer", [
    ("01_Juniper_Transit/03_safety_footwear_invoice.pdf", "Dockstep Industrial Footwear", "05DEMOX0119D1ZX",
     "Lockstep Footwear Works"),
    ("02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf", "Rivetlane Metals Distribution", "05DEMOX0071R1ZX",
     "Arcbeam Rolling Works"),
])
def test_CD_seller_and_manufacturer_are_separate(path, seller, gstin, manufacturer):
    doc = structured(path)
    p = doc.parties
    assert p["seller"].name.value == seller and p["seller"].gstin.value == gstin
    assert p["manufacturer"].name.value == manufacturer
    assert p["manufacturer"].gstin is None  # not printed for the manufacturer, so not established
    assert p["manufacturer"].name.evidence.line_ids != p["seller"].name.evidence.line_ids
    assert check(doc, "total").status == "ok"


# E. Credit note -------------------------------------------------------------------------


def test_E_credit_note_negative_values_and_original_reference():
    doc = structured("02_Meridian_Venue_Works/02_credit_note_with_original_reference.pdf")
    assert doc.document_type == "credit_note"
    assert doc.fields["invoice_number"].value == "CN-RM-071"
    assert doc.fields["original_invoice_reference"].value == "RM-071"
    assert doc.parties["seller"].name.value == "Rivetlane Metals Distribution"
    assert doc.line_items and all(i.amount < 0 and i.unit_price < 0 for i in doc.line_items)
    assert doc.subtotal.value == D("-1782.00") and doc.total.value == D("-2102.76")
    assert check(doc, "total").status == "ok"


# F. Manufacturer registration -----------------------------------------------------------


def test_F_registration_registrant_is_not_a_seller():
    doc = structured("02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf")
    assert doc.document_type == "gst_registration"
    r = doc.parties["gst_registrant"]
    assert r.name.value == "Arcbeam Rolling Works"
    assert r.gstin is not None and r.gstin.status == "needs_review"  # the scanned GSTIN reads malformed
    assert "GSTIN_INVALID_FORMAT" in codes(doc)
    assert all(doc.parties[k].name is None for k in ("seller", "bill_to", "ship_to", "manufacturer"))
    assert doc.fields == {} and doc.line_items == []


# G. PNG scanned invoice -----------------------------------------------------------------


def test_G_png_rows_3240_vs_printed_3250():
    doc = structured("04_OCR_And_Recovery/03_scanned_invoice.png")
    assert doc.fields["invoice_number"].value == "QP-2026-031"
    assert doc.parties["seller"].name.value == "Quartz Paper Co."
    assert doc.parties["bill_to"].name.value == "Pine Studio"
    assert sum(i.amount for i in doc.line_items) == D("3240.00") and len(doc.line_items) == 3
    assert doc.total.value == D("3250.00")
    w = next(w for w in doc.warnings if w.code == "TOTAL_MISMATCH")
    assert (w.calculated, w.displayed, w.difference) == (D("3240.00"), D("3250.00"), D("10.00"))


# H. Page-one-only timber image ----------------------------------------------------------


@pytest.mark.parametrize("path", ["04_OCR_And_Recovery/timber_invoice_handwritten_page.png",
                                  "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"])
def test_H_page_one_only_has_page_subtotal_but_no_document_total(path):
    doc = structured(path)
    assert [p.value for p in doc.page_subtotals] == [D("139876.00")]
    assert doc.total is None and doc.subtotal is None
    assert "TOTAL_MISSING" in codes(doc)
    assert doc.as_dict()["totals"]["total"] is None


def test_rotated_jpeg_gstin_kept_as_read_and_flagged():
    doc = structured("04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg")
    g = doc.parties["seller"].gstin
    assert g.value == "OSDEMOX0205T1ZX" and g.status == "needs_review"
    assert any("position 1" in p for p in g.checks["problems"])


# Other types ----------------------------------------------------------------------------


def test_register_keeps_its_own_structure():
    doc = structured("02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf")
    assert doc.document_type == "register" and doc.line_items == [] and doc.total is None
    reg = doc.register
    assert reg["rows"] == 173 and reg["section_column"] == "Section"
    assert reg["rows_by_section"] == {"B2B": 119, "CREDIT": 21, "AMEND": 20, "B2C": 13}


@pytest.mark.parametrize("path, expected", [
    ("03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf", "notice"),
    ("03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf", "agreement"),
    ("04_OCR_And_Recovery/01_text_invoice.pdf", "invoice"),
])
def test_document_types(path, expected):
    assert structured(path).document_type == expected


def test_text_invoice_handling_charge_and_total():
    doc = structured("04_OCR_And_Recovery/01_text_invoice.pdf")
    assert doc.fields["invoice_number"].value == "JT-2026-014"
    assert len(doc.line_items) == 3  # the Handling row is a charge, not an item
    assert [(c.label, c.value) for c in doc.charges] == [("Handling", D("300.00"))]
    assert doc.total.value == D("11890.00") and check(doc, "total").status == "ok"
