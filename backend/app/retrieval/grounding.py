"""Server-side validation of provider claims. Applied to EVERY provider (extractive or model):

1. every cited id must be one of the evidence items this request retrieved for this
   (firm, client, READY) scope - ids the model invents, or chunks from elsewhere, are rejected;
2. a claim must cite at least one item;
3. identifiers and numbers in a claim (GSTINs, document numbers, amounts, day counts) must
   literally appear in the cited evidence text - a value the evidence does not contain is
   rejected, so no value can be invented. (Attributing a real value to the wrong party is
   prevented by the provider: the extractive answerer only reads a party's own card, and
   the model prompt forbids it; the citation then shows which card the value came from.)
If no answering claim survives, the result is "not found".
"""

import re

from app.llm.answer import NOT_FOUND, ProviderAnswer

VALUE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9/-]*\d)[A-Za-z0-9](?:[A-Za-z0-9,./-]*[A-Za-z0-9])?(?![A-Za-z0-9])")


def _norm(t: str) -> str:
    return re.sub(r"[\s,]", "", t.lower())


def values_in(text: str) -> list[str]:
    out = []
    for m in VALUE.finditer(text):
        out.append(m.group(0).strip(".,/-"))
    return out


def validate(answer: ProviderAnswer, evidence: dict[str, dict]) -> tuple[ProviderAnswer, list[dict]]:
    kept, rejected = [], []
    for c in answer.claims:
        unknown = [i for i in c.evidence_ids if i not in evidence]
        if not c.evidence_ids or unknown:
            rejected.append({"claim": c.text[:200], "reason": f"cites evidence that was not retrieved: {unknown or 'none'}"})
            continue
        cited = _norm(" ".join(evidence[i]["text"] for i in c.evidence_ids))
        missing = [v for v in values_in(c.text) if _norm(v) not in cited]
        if missing:
            rejected.append({"claim": c.text[:200], "reason": f"values not present in the cited evidence: {missing}"})
            continue
        kept.append(c)
    answering = [c for c in kept if c.role != "gap"]
    status = answer.status
    if not answering:
        status = "not_found"
    elif status == "not_found":
        status = "answered"
    if status == "conflict" and len(answering) < 2:
        status = "answered"
    return ProviderAnswer(status, kept, answer.explanation), rejected


__all__ = ["validate", "NOT_FOUND"]
