"""Answer layer without the database: the deterministic answerer, the server-side grounding
validator (applied to every provider) and the optional external provider with a fake client.
No network, no API key."""

import json
from types import SimpleNamespace

import pytest

from app.llm.answer import (NOT_FOUND, AnthropicAnswerProvider, Claim, ExtractiveAnswerProvider,
                            FallbackAnswerProvider, ProviderAnswer, get_answer_provider)
from app.retrieval.extractive import answer, plan
from app.retrieval.grounding import validate


def card(eid, role, name, gstin=None, goods=(), doc_type="invoice", number="INV-1", status="ok"):
    text = f"{role} on {doc_type} {number}: {name}." + (f" GSTIN: {gstin}." if gstin else "")
    return {"id": eid, "chunk_id": int(eid[1:]), "document_id": f"doc-{number}", "document": f"{number}.pdf",
            "page": 1, "page_end": 1, "section": None, "kind": "fact_card", "text": text, "context": "",
            "line_ids": [], "bbox": None,
            "meta": {"role": role, "name": name, "gstin": gstin, "gstin_status": status, "goods": list(goods),
                     "document_type": doc_type, "document_number": number}}


def passage(eid, text, section="1. General", page=1, doc="agreement.pdf"):
    return {"id": eid, "chunk_id": int(eid[1:]), "document_id": doc, "document": doc, "page": page, "page_end": page,
            "section": section, "kind": "clause", "text": f"{section}\n{text}", "context": "", "line_ids": ["l1"],
            "bbox": [0.1, 0.1, 0.9, 0.2], "meta": {}}


# ------------------------------------------------------------------ question planning


def test_plan_splits_clauses_and_resolves_pronouns():
    steps = plan("Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?")
    assert [s["roles"] for s in steps] == [["seller"], ["manufacturer"], ["manufacturer"]]
    assert steps[0]["topics"] == ["steel"] and steps[1]["topics"] == ["steel"]  # "it" = the steel
    assert steps[2]["gstin"] and not steps[0]["gstin"]


def test_plan_ignores_role_verbs_outside_who_questions():
    assert plan("Does the service notice state a different deadline, or does the agreement supply it?") == []
    assert plan("Who supplied our steel stock, timber and safety shoes?")[0]["topics"] == [
        "steel", "stock", "timber", "safety", "shoes"]


def test_plan_treats_each_question_sentence_as_its_own_clause():
    """The goods of the first question must not move to the GSTIN question that follows it."""
    steps = plan("Who supplied our steel stock, timber and safety shoes? What GSTIN is listed for the timber supplier?")
    assert [(s["roles"], s["gstin"]) for s in steps] == [(["seller"], False), (["seller"], True)]
    assert steps[0]["topics"] == ["steel", "stock", "timber", "safety", "shoes"]
    assert steps[1]["topics"] == ["timber"]


def test_two_sentence_party_question_answers_both_parts():
    evidence = [card("E1", "seller", "Plank Timber Co", "05PPPPP1111P1Z5", ["Pine board"], number="T-1"),
                card("E2", "seller", "Bootmakers Ltd", "05BBBBB1111B1Z5", ["Safety shoes"], number="S-1"),
                card("E3", "seller", "Girder Steel", "05GGGGG1111G1Z5", ["Steel angle"], number="G-1")]
    a = answer("Who supplied our steel, pine board and safety shoes? What GSTIN is listed for the pine board supplier?",
               evidence)
    texts = [c.text for c in a.claims]
    assert a.status == "answered"
    assert sum(t.startswith("Supplier (seller):") for t in texts) == 3  # every supplier named once
    gstin_claims = [t for t in texts if "GSTIN" in t]
    assert len(gstin_claims) == 1 and "Plank Timber Co" in gstin_claims[0] and "05PPPPP1111P1Z5" in gstin_claims[0]


# ------------------------------------------------------------------ party answers


EVIDENCE = [
    card("E1", "seller", "Rivet Distribution", "05ABCDE1234F1Z5", ["Steel angle"]),
    card("E2", "manufacturer", "Arc Rolling Works", None, ["Steel angle"]),
    card("E3", "gst_registrant", "Arc Rolling Works", "05ZZZZZ9999Z1Z5", doc_type="gst_registration", number="REG"),
    card("E4", "seller", "Bootmakers Ltd", "05BBBBB1111B1Z5", ["Safety shoes"], number="INV-2"),
]


def test_supplier_is_matched_by_goods():
    a = answer("Who supplied our safety shoes?", EVIDENCE)
    assert a.status == "answered" and len(a.claims) == 1
    assert "Bootmakers Ltd" in a.claims[0].text and a.claims[0].evidence_ids == ["E4"]


def test_manufacturer_gstin_comes_only_from_a_registration_with_the_same_name():
    a = answer("Who manufactured the steel and what is the manufacturer's GSTIN?", EVIDENCE)
    text = " ".join(c.text for c in a.claims)
    assert "Arc Rolling Works" in text and "05ZZZZZ9999Z1Z5" in text and "05ABCDE1234F1Z5" not in text
    reg = next(c for c in a.claims if "05ZZZZZ9999Z1Z5" in c.text)
    assert "E3" in reg.evidence_ids and "prints no GSTIN" in reg.text  # the source of the value is explicit


def test_manufacturer_gstin_is_not_found_without_a_matching_registration():
    ev = [e for e in EVIDENCE if e["id"] != "E3"] + [
        card("E5", "gst_registrant", "Arc Rolling Works Pvt", "05YYYYY8888Y1Z5", doc_type="gst_registration")]
    a = answer("What GSTIN belongs to the manufacturer of the steel?", ev)
    assert a.status == "not_found"
    assert "05ABCDE1234F1Z5" not in a.explanation and "05YYYYY8888Y1Z5" not in a.explanation  # a similar name is not enough


def test_gstin_needing_review_is_reported_as_read_not_corrected():
    ev = [card("E1", "seller", "Timber Co", "OSDEMOX0205T1ZX", ["Timber"], status="needs_review")]
    a = answer("What GSTIN is listed for the timber supplier?", ev)
    assert "OSDEMOX0205T1ZX" in a.claims[0].text and "needs review" in a.claims[0].text


def test_role_absent_from_evidence_is_not_found():
    a = answer("Who is the consignee?", EVIDENCE)
    assert a.status == "not_found" and a.claims == []


@pytest.mark.parametrize("question", ["Who is the CEO of Rivet Distribution?",
                                      "What is the head office of Arc Rolling Works?"])
def test_unstated_detail_about_a_named_party_is_not_found(question):
    """Naming a party does not make its fact card an answer to a detail no document states."""
    a = answer(question, EVIDENCE)
    assert a.status == "not_found" and a.claims == []


def test_named_party_questions_that_the_evidence_covers_are_still_answered():
    assert answer("Rivet Distribution", EVIDENCE).status == "answered"  # exact-name lookup
    assert answer("What did Rivet Distribution supply?", EVIDENCE).status == "answered"  # role verb, not a detail
    a = answer("Who supplied our steel?", EVIDENCE)  # party mode is unchanged
    assert a.status == "answered" and "Rivet Distribution" in a.claims[0].text


# ------------------------------------------------------------------ passage answers

AGREEMENT = [
    passage("E1", "Claims for ordinary late delivery must be lodged within 30 days of the planned delivery date.",
            "1. Definitions > 1.2 Claims", page=1),
    passage("E2", "Refrigerated cargo must be logged at every handover. Readings do not set any claim period.",
            "7. Cold storage > 7.2 Handling", page=7),
    passage("E3", "For refrigerated perishable shipments that arrive late, a claim must be lodged within 5 business "
            "days of the planned delivery date. This rule replaces the general claims period in section 1.",
            "10. Special cargo > 10.2 Perishable claims", page=10),
]


def test_specific_clause_with_precedence_answers_and_explains_the_general_rule():
    a = answer("What is the claim deadline for late refrigerated perishable shipments?", [AGREEMENT[2], *AGREEMENT[:2]])
    assert a.status == "answered"
    assert "within 5 business days" in a.claims[0].text and a.claims[0].evidence_ids == ["E3"]
    assert any("replaces the general claims period" in c.text for c in a.claims)


def test_different_values_without_precedence_are_a_conflict():
    ev = [passage("E1", "A remedy request for late refrigerated perishable shipments must be lodged within 10 days.",
                  "Schedule A"),
          passage("E2", "A remedy request for late refrigerated perishable shipments must be lodged within 21 days.",
                  "Schedule B", doc="amendment.pdf")]
    a = answer("What is the deadline for a remedy request for late refrigerated perishable shipments?", ev)
    assert a.status == "conflict" and len(a.claims) == 2 and "does not say which one prevails" in a.explanation


def test_statement_that_a_document_does_not_set_the_value_is_reported():
    ev = [passage("E1", "This notice records the delayed shipment. It does not change or state the filing deadline. "
                  "Consult the applicable schedule in the signed agreement.", "INCIDENT", doc="notice.pdf")]
    a = answer("Does the notice state a different filing deadline?", ev)
    assert a.status == "answered"
    assert [c.text for c in a.claims] == ["“It does not change or state the filing deadline.”",
                                          "“Consult the applicable schedule in the signed agreement.”"]


def test_requested_kind_of_value_must_be_present():
    a = answer("What is the insurance policy number for late refrigerated shipments?", AGREEMENT)
    assert a.status == "not_found"
    a = answer("What is the claim deadline for a delayed aircraft engine?", [passage("E1", "Engines are inspected on arrival.")])
    assert a.status == "not_found"


# ------------------------------------------------------------------ grounding validation

EV = {e["id"]: e for e in EVIDENCE}


def test_claims_citing_unretrieved_evidence_are_rejected():
    raw = ProviderAnswer("answered", [Claim("Seller: Rivet Distribution.", ["E99"]),
                                      Claim("Seller: Rivet Distribution.", [])])
    result, rejected = validate(raw, EV)
    assert result.status == "not_found" and result.claims == [] and len(rejected) == 2


def test_values_absent_from_the_cited_evidence_are_rejected():
    # a model attributing the seller's GSTIN to the manufacturer, citing the manufacturer card
    raw = ProviderAnswer("answered", [Claim("Manufacturer Arc Rolling Works has GSTIN 05ABCDE1234F1Z5.", ["E2"]),
                                      Claim("Manufacturer: Arc Rolling Works.", ["E2"])])
    result, rejected = validate(raw, EV)
    assert [c.text for c in result.claims] == ["Manufacturer: Arc Rolling Works."]
    assert "05ABCDE1234F1Z5" in rejected[0]["reason"]


def test_invented_numbers_are_rejected():
    raw = ProviderAnswer("answered", [Claim("The deadline is 7 days.", ["E3"])])
    result, _ = validate(raw, {e["id"]: e for e in AGREEMENT})
    assert result.status == "not_found"


def test_conflict_needs_two_surviving_claims():
    raw = ProviderAnswer("conflict", [Claim("Seller: Rivet Distribution.", ["E1"]), Claim("Bogus 123456.", ["E1"])])
    result, _ = validate(raw, EV)
    assert result.status == "answered"


# ------------------------------------------------------------------ providers


def fake_client(payload=None, stop_reason="end_turn", error=None):
    calls = []

    def create(**kw):
        calls.append(kw)
        if error:
            raise error
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])

    return SimpleNamespace(messages=SimpleNamespace(create=create)), calls


def test_external_provider_receives_only_the_retrieved_evidence():
    client, calls = fake_client({"status": "answered", "claims": [{"text": "Seller: Rivet Distribution.",
                                                                   "evidence_ids": ["E1"]}]})
    p = AnthropicAnswerProvider("configured-model", client=client)
    a = p.answer("Who supplied the steel?", EVIDENCE[:2])
    assert a.claims[0].evidence_ids == ["E1"]
    sent = json.loads(calls[0]["messages"][0]["content"])
    assert calls[0]["model"] == "configured-model"
    assert [e["id"] for e in sent["evidence"]] == ["E1", "E2"] and set(sent) == {"question", "evidence"}
    assert "meta" not in sent["evidence"][0]


@pytest.mark.parametrize("kw", [{"error": TimeoutError("network")}, {"payload": "not json"},
                                {"payload": {}, "stop_reason": "refusal"}])
def test_external_provider_failures_fall_back_to_extractive(kw):
    client, _ = fake_client(**kw)
    p = FallbackAnswerProvider(AnthropicAnswerProvider("m", client=client))
    a = p.answer("Who supplied our safety shoes?", EVIDENCE)
    assert "Bootmakers Ltd" in a.claims[0].text and p.last_error


def test_default_provider_is_extractive_without_configuration(monkeypatch, settings_override):
    settings_override(llm_provider="anthropic", llm_model_answer="")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert isinstance(get_answer_provider(), ExtractiveAnswerProvider)
    assert NOT_FOUND == "Not found in the indexed documents."


def test_identifier_lookup_vs_a_different_value_about_an_identifier():
    rows = [passage("E1", "Row 4: Counterparty Alpha Traders, GSTIN 05ABCDE1234F1Z5, gross 1,200.00.", "Register"),
            passage("E2", "Shipment TC-7713 was received late at the north terminal.", "Notice")]
    a = answer("Which entries list GSTIN 05ABCDE1234F1Z5?", rows)
    assert a.status == "answered" and a.claims[0].evidence_ids == ["E1"]
    a = answer("What is the insurance policy number for shipment TC-7713?", rows)
    assert a.status == "not_found"
