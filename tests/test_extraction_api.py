"""Extraction through the real worker and API: stored pages, inspection endpoints, JSON
export, page images, authorization of every evidence URL, idempotency and failures."""

import io
import uuid

import pytest
from PIL import Image
from sqlalchemy import text

from app.db import get_engine
from tests import synthetic as S
from tests.conftest import CORRUPT_PDF, db_all, db_scalar, run_worker_until_idle, upload

JUNIPER, MERIDIAN, OCR_LAB = "Juniper Transit", "Meridian Venue Works", "OCR and Recovery Lab"


@pytest.fixture
def docs(demo_world, login_as):
    """A digital PDF, a rotated scanned JPEG with a pen mark, and a QUEUED-only document."""
    asha = login_as("asha@ledgerline.demo")
    juniper = demo_world["clients"][JUNIPER]
    scan = S.render(S.digital_pdf([S.INVOICE_LINES]), dpi=200)
    W, H = scan.size
    marked = S.scribble(scan, (int(295 / 595 * W), int(232 / 842 * H), int(345 / 595 * W), int(250 / 842 * H)), seed=7, strokes=12)
    r = upload(asha, juniper, ("digital.pdf", S.digital_pdf([S.INVOICE_LINES], fontsize=11)),
               ("photo.jpg", S.image_bytes(marked.rotate(90, expand=True), "JPEG")))
    digital, photo = (x["document_id"] for x in r.json()["results"])
    run_worker_until_idle()
    queued = upload(asha, juniper, ("later.pdf", S.digital_pdf([[(72, 100, "queued only")]]))).json()["results"][0]["document_id"]
    return {"client": juniper, "digital": digital, "photo": photo, "queued": queued}


def base(d, key):
    return f"/api/clients/{d['client']}/documents/{d[key]}"


def test_pages_are_stored_with_transcription_layout_and_evidence(docs, login_as):
    asha = login_as("asha@ledgerline.demo")
    page = asha.get(f"{base(docs, 'digital')}/pages/1").json()
    assert page["document_id"] == docs["digital"] and page["page_no"] == 1
    assert page["method"] == "text_layer" and page["rotation_applied"] == 0 and page["extracted"] is True
    assert "Invoice number: SYN-7781" in page["transcription"]
    layout = page["layout"]
    assert layout["schema"] == "practicedesk.page_layout/1" and "normalised" in layout["coordinates"]
    line = next(l for l in layout["lines"] if "SYN-7781" in l["text"])
    assert line["id"].startswith("p1-l") and line["source"] == "text_layer" and line["status"] == "clear"
    assert all(0 <= v <= 1 for v in line["bbox"]) and line["words"][0]["bbox"]


def test_scanned_photo_is_rotated_ocred_and_flagged(docs, login_as):
    asha = login_as("asha@ledgerline.demo")
    page = asha.get(f"{base(docs, 'photo')}/pages/1").json()
    assert page["method"] == "ocr" and page["rotation_applied"] == 90 and page["ocr_confidence"] > 80
    assert "SYN-7781" in page["transcription"]
    flags = page["layout"]["flags"]
    assert flags and page["flagged_regions"] == len(flags)
    assert {f["status"] for f in flags} <= {"uncertain", "illegible", "needs_review"}
    codes = {w["code"] for w in page["warnings"]}
    assert {"ROTATION_CORRECTED", "FLAGGED_REGIONS", "VISION_UNAVAILABLE"} <= codes
    # Without any vision provider the document still finished.
    status = asha.get(f"{base(docs, 'photo')}/status").json()
    assert status["status"] == "READY" and "extract" in status["completed_stages"]


def test_export_contract(docs, login_as):
    asha = login_as("asha@ledgerline.demo")
    r = asha.get(f"{base(docs, 'photo')}/extraction")
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    body = r.json()
    assert body["schema"] == "practicedesk.extraction_export/1"
    assert body["document"]["document_id"] == docs["photo"] and body["document"]["searchable"] is False
    assert body["structured"]["schema"] == "practicedesk.structured/1"  # Phase 4 structured result
    assert body["structured"]["document_id"] == docs["photo"]
    assert body["summary"]["methods"] == {"ocr": 1} and body["summary"]["rotation_corrected_pages"] == [1]
    assert body["summary"]["vision"] == {"provider": "fake", "available": False}
    assert body["warnings"] and all(w["page_no"] == 1 for w in body["warnings"])
    (p1,) = body["pages"]
    assert p1["image_url"] == f"{base(docs, 'photo')}/pages/1/image"
    assert p1["layout"]["flags"]
    dl = asha.get(f"{base(docs, 'photo')}/extraction?download=true")
    assert dl.headers["content-disposition"].startswith("attachment;") and "photo.jpg.extraction.json" in dl.headers["content-disposition"]


def test_page_image_is_served_upright(docs, login_as):
    asha = login_as("asha@ledgerline.demo")
    r = asha.get(f"{base(docs, 'photo')}/pages/1/image?max_px=800")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "private, no-store"
    img = Image.open(io.BytesIO(r.content))
    assert max(img.size) <= 800 and img.height > img.width  # rotated photo is served portrait
    r = asha.get(f"{base(docs, 'digital')}/pages/1/image")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")


def test_page_routes_validate_input_after_authorization(docs, login_as):
    asha = login_as("asha@ledgerline.demo")
    assert asha.get(f"{base(docs, 'digital')}/pages/2").status_code == 404
    assert asha.get(f"{base(docs, 'digital')}/pages/2/image").status_code == 404
    assert asha.get(f"{base(docs, 'digital')}/pages/0").status_code == 422
    assert asha.get(f"{base(docs, 'digital')}/pages/1/image?max_px=99999").status_code == 422
    r = asha.get(f"{base(docs, 'queued')}/pages/1")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "EXTRACTION_NOT_COMPLETE"
    assert asha.get(f"{base(docs, 'queued')}/extraction").status_code == 409


# ---------------------------------------------------------------- authorization of evidence URLs


def _evidence_urls(d, key):
    b = base(d, key)
    return [f"{b}/pages", f"{b}/pages/1", f"{b}/pages/1/image", f"{b}/extraction", f"{b}/extraction?download=true"]


@pytest.mark.parametrize("email", ["owner@northstar.demo", "omar@northstar.demo", "ravi@ledgerline.demo"])
def test_other_firm_and_unassigned_members_cannot_open_evidence(docs, login_as, email):
    c = login_as(email)
    for url in _evidence_urls(docs, "photo") + _evidence_urls(docs, "digital"):
        r = c.get(url)
        assert r.status_code == 403, (email, url, r.status_code)
        assert b"SYN-7781" not in r.content and not r.content.startswith(b"\x89PNG")


@pytest.mark.parametrize("email", ["asha@ledgerline.demo", "owner@ledgerline.demo", "accounts@juniper.demo"])
def test_assigned_members_and_the_clients_own_user_can_open_evidence(docs, login_as, email):
    c = login_as(email)
    for url in _evidence_urls(docs, "photo"):
        assert c.get(url).status_code == 200, (email, url)


def test_evidence_urls_cannot_be_reused_under_another_client(docs, login_as, demo_world):
    """Ravi may open Meridian. A Juniper page URL rewritten to Meridian's client ID still fails,
    as does a random document ID: unknown and forbidden look the same."""
    ravi = login_as("ravi@ledgerline.demo")
    meridian = demo_world["clients"][MERIDIAN]
    for url in _evidence_urls(docs, "photo"):
        swapped = url.replace(docs["client"], meridian)
        assert ravi.get(swapped).status_code == 403, swapped
    asha = login_as("asha@ledgerline.demo")
    missing = asha.get(f"/api/clients/{docs['client']}/documents/{uuid.uuid4()}/pages/1/image")
    forbidden = ravi.get(f"{base(docs, 'photo')}/pages/1/image")
    assert missing.status_code == forbidden.status_code == 403 and missing.json() == forbidden.json()


def test_unauthenticated_evidence_access_is_refused(docs, new_client):
    anon = new_client()
    for url in _evidence_urls(docs, "photo"):
        assert anon.get(url).status_code == 401


# ---------------------------------------------------------------- idempotency and failure


def test_re_running_extraction_replaces_its_output(docs, login_as):
    """Simulate a retry/crash after extraction wrote its output: extraction runs again and
    the page rows are replaced, not duplicated."""
    asha = login_as("asha@ledgerline.demo")
    before = asha.get(f"{base(docs, 'digital')}/extraction").json()["pages"]
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE documents SET status = 'QUEUED', completed_stages = ARRAY['inspect'] WHERE id = :d"),
                     {"d": docs["digital"]})
        conn.execute(text("UPDATE jobs SET status = 'queued', attempts = 0, run_after = now() WHERE document_id = :d"),
                     {"d": docs["digital"]})
    run_worker_until_idle()
    assert asha.get(f"{base(docs, 'digital')}/status").json()["status"] == "READY"
    after = asha.get(f"{base(docs, 'digital')}/extraction").json()["pages"]
    assert db_scalar("SELECT count(*) FROM document_pages WHERE document_id = :d", d=docs["digital"]) == 1
    strip = lambda pages: [{k: v for k, v in p.items() if k not in ("extract_ms",)} for p in pages]  # noqa: E731
    assert strip(after) == strip(before)
    events = [r.event for r in db_all("SELECT event FROM document_events WHERE document_id = :d ORDER BY id",
                                      d=docs["digital"])]
    assert events.count("READY") == 2


def test_extraction_failure_is_reported_as_extraction(demo_world, login_as, monkeypatch):
    from app.extraction import pipeline

    def broken(*a, **k):
        raise RuntimeError("OCR engine crashed")

    monkeypatch.setattr(pipeline, "extract_pdf_page", broken)
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    r = upload(asha, juniper, ("a.pdf", S.digital_pdf([[(72, 100, "fails")]])), ("b.png", S.image_bytes(Image.new("L", (300, 200), 255))))
    bad, good = (x["document_id"] for x in r.json()["results"])
    run_worker_until_idle()
    s = asha.get(f"/api/clients/{juniper}/documents/{bad}/status").json()
    assert (s["status"], s["failed_stage"], s["error_code"], s["attempts"]) == ("FAILED", "EXTRACTION", "EXTRACTION_ERROR", 3)
    assert s["retryable"] is True  # environmental: a retry may succeed once fixed
    assert asha.get(f"/api/clients/{juniper}/documents/{good}/status").json()["status"] == "READY"  # not blocked


def test_corrupt_pdf_has_no_pages_to_inspect(demo_world, login_as):
    asha, juniper = login_as("asha@ledgerline.demo"), demo_world["clients"][JUNIPER]
    doc = upload(asha, juniper, ("broken.pdf", CORRUPT_PDF)).json()["results"][0]["document_id"]
    run_worker_until_idle()
    b = f"/api/clients/{juniper}/documents/{doc}"
    s = asha.get(f"{b}/status").json()
    assert (s["status"], s["failed_stage"], s["error_code"]) == ("FAILED", "EXTRACTION", "UNREADABLE_FILE")
    assert asha.get(f"{b}/pages").json()["pages"] == []
    assert asha.get(f"{b}/extraction").status_code == 409
    assert asha.get(f"{b}/pages/1/image").status_code == 404
