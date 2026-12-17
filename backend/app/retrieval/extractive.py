"""Deterministic extractive answering (no model). Two modes, both quoting evidence only:

PARTY MODE - the question asks about a party role (supplier/seller, manufacturer, buyer,
consignee, GST registrant). The question is split into clauses ("who supplied our steel",
"who manufactured it", "what GSTIN belongs to the manufacturer"); each clause is answered
from structured fact cards of that role whose goods/name match the clause's topic words.
A GSTIN is reported ONLY from the same party's own card, or from a GST registration record
whose registrant has exactly the same legal name (stated as such). Nothing is transferred
from one party to another; a missing value becomes a gap ("not found").

PASSAGE MODE - everything else. Evidence sentences are scored by semantic similarity to the
question plus coverage of the question's focus terms (sentence + its section heading). The
answer sentence must also contain the KIND of value asked for (a duration for a deadline, a
date for "when", an amount, an identifier) and, for identifiers/dates/amounts, the words that
qualify it ("policy number" needs "policy"). Statements that a document does NOT state or
change something are kept as qualifiers. Sentences elsewhere with a different value of the same
kind are reported as related; if none of the evidence says which prevails, status = conflict.
"""

import re

from app.llm.answer import NOT_FOUND, Claim, ProviderAnswer
from app.retrieval.search import STOPWORDS

# Role NOUNS always name a party; role VERBS only in a "who ..." clause ("who supplied our
# steel" is a party question, "does the agreement supply it" is not).
ROLE_NOUNS = {
    "seller": ["supplier", "suppliers", "vendor", "vendors", "seller", "sellers"],
    "manufacturer": ["manufacturer", "manufacturers", "maker", "producer"],
    "bill_to": ["buyer", "customer", "purchaser"],
    "ship_to": ["consignee"],
    "gst_registrant": ["registrant"],
}
ROLE_VERBS = {
    "seller": ["supplied", "supplies", "supply", "sold", "sells"],
    "manufacturer": ["manufactured", "manufactures", "made", "produced", "makes"],
    "bill_to": ["billed", "bought", "purchased"],
    "ship_to": ["shipped", "delivered"],
}
ROLE_OF = {w: r for r, ws in ROLE_NOUNS.items() for w in ws}
VERB_ROLE_OF = {w: r for r, ws in ROLE_VERBS.items() for w in ws}
ROLE_LABEL = {"seller": "Supplier (seller)", "manufacturer": "Manufacturer", "bill_to": "Buyer",
              "ship_to": "Consignee", "gst_registrant": "GST registrant"}
GSTIN_WORDS = {"gstin", "gst", "gstins"}
FILLER = {"who", "what", "which", "belongs", "belong", "listed", "named", "printed", "shown", "name", "names",
          "number", "registration", "registered", "it", "them", "they", "one", "ones", "also", "each", "both",
          # document nouns say where to look, not which goods: "the supplier on the invoice"
          "invoice", "invoices", "bill", "bills", "document", "documents", "credit", "note", "notes", "record",
          "records", "certificate", "receipt", "receipts"}

DURATION = re.compile(r"\b\d+[\s-]*(?:calendar[\s-]+|business[\s-]+|working[\s-]+)?(?:day|week|month|year|hour)s?\b", re.I)
DATE_RX = re.compile(r"\b\d{1,2}[\s/.-]+(?:[A-Za-z]{3,9}|\d{1,2})[\s/.-]+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b")
MONEY = re.compile(r"\b\d{1,3}(?:,\d{2,3})+(?:\.\d{2})?\b|\b\d+\.\d{2}\b")
IDENT = re.compile(r"\b(?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{2,}\b")
NEGATED_STATEMENT = re.compile(
    r"\b(does|do|did|is|are)\s+not\s+(?:itself\s+)?(change|state|set|amend|alter|determine|establish|modify|"
    r"override|a|an)\b|\bnot\s+(?:an?\s+)?amendments?\b", re.I)
REFERRAL = re.compile(r"^(consult|see|refer to|use|check)\b", re.I)
PRECEDENCE = re.compile(r"\b(overrides?|supersedes?|replaces?|takes? precedence|prevails?|instead of|notwithstanding|"
                        r"applies to standard|do(?:es)? not amend)\b", re.I)

LIMIT_CUE = re.compile(r"\b(within|no later than|not later than|deadline|before|by|limit|period|must|shall)\b", re.I)
ATTRIBUTES = [  # (kind, trigger words, pattern the answer must contain)
    ("duration", {"deadline", "deadlines", "long", "within", "period", "limit", "days", "window"}, DURATION),
    ("date", {"date", "when", "dated"}, DATE_RX),
    ("amount", {"amount", "total", "much", "cost", "price", "value", "sum", "paid", "payable"}, MONEY),
    ("identifier", {"number", "no", "id", "reference", "code", "gstin"}, IDENT),
]
QUALIFIED = {"date", "amount", "identifier"}


def _stem(w: str) -> str:
    w = w.lower()
    for suf in ("ings", "ing", "ies", "ied", "es", "ed", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
    return w


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", text.lower())


def _covers(term: str, words: set[str]) -> bool:
    s = _stem(term)
    return any(w == term or _stem(w) == s or (len(s) >= 5 and w.startswith(s)) for w in words)


# ------------------------------------------------------------------ party mode


def _clauses(question: str) -> list[list[str]]:
    # A question mark ends a sentence: "... safety shoes? What GSTIN ..." is two clauses, so the
    # goods of the first question are not attached to the second.
    q = question.lower()
    parts = re.split(r"[?,;]|\band\s+(?=(?:who|what|which|where|when|whose|how)\b)", q)
    return [_words(p) for p in parts if _words(p)]


def plan(question: str) -> list[dict]:
    """[{roles, gstin, topics}] per clause; pronoun clauses inherit the previous topics."""
    out, last_topics = [], []
    for words in _clauses(question):
        roles = [ROLE_OF[w] for w in words if w in ROLE_OF]
        if "who" in words or "whom" in words:
            roles += [VERB_ROLE_OF[w] for w in words if w in VERB_ROLE_OF]
        roles = list(dict.fromkeys(roles))
        gstin = bool(GSTIN_WORDS & set(words))
        topics = [w for w in words if w not in STOPWORDS and w not in ROLE_OF and w not in VERB_ROLE_OF
                  and w not in GSTIN_WORDS
                  and w not in FILLER and len(w) > 2]
        if not roles and not gstin:
            if topics and out:
                out[-1]["topics"] += topics  # "..., timber and safety shoes" continues the previous clause
            continue
        if not topics:
            topics = list(last_topics)
        out.append({"roles": roles, "gstin": gstin, "topics": topics})
        last_topics = topics
    # a GSTIN clause without its own role refers to the previous clause's role
    for i, c in enumerate(out):
        if c["gstin"] and not c["roles"] and i:
            c["roles"] = out[i - 1]["roles"][-1:]
    return [c for c in out if c["roles"]]


def _norm_name(n: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (n or "").lower())


def _matches_topics(card: dict, topics: list[str]) -> bool:
    if not topics:
        return True
    words = set(_words(" ".join(card["meta"].get("goods") or []) + " " + (card["meta"].get("name") or "")))
    return any(_covers(t, words) for t in topics)


def _gstin_phrase(meta: dict) -> str:
    g = meta["gstin"]
    if meta.get("gstin_status") == "needs_review":
        return f"{g} (as read; it fails the GSTIN format check and needs review against the original)"
    return g


def party_answer(question: str, evidence: list[dict]) -> ProviderAnswer | None:
    steps = plan(question)
    if not steps:
        return None
    cards = [e for e in evidence if e["kind"] == "fact_card"]
    claims: list[Claim] = []
    answered_any, gaps = False, []
    for step in steps:
        for role in step["roles"]:
            matched = [c for c in cards if c["meta"].get("role") == role and _matches_topics(c, step["topics"])]
            if not matched:
                topic = f" for {' '.join(step['topics'])}" if step["topics"] else ""
                gaps.append(f"No {ROLE_LABEL[role].lower()}{topic} is named in the indexed documents.")
                continue
            groups: dict[str, list[dict]] = {}
            # invoices before credit notes, so goods and wording come from the original supply
            matched.sort(key=lambda c: (c["meta"].get("document_type") != "invoice", c["id"]))
            for c in matched:
                groups.setdefault(_norm_name(c["meta"].get("name")), []).append(c)
            for cards_of_party in groups.values():
                main = cards_of_party[0]
                m = main["meta"]
                docs = ", ".join(dict.fromkeys(f"{c['meta']['document_type'].replace('_', ' ')} "
                                               f"{c['meta'].get('document_number') or c['document']}"
                                               for c in cards_of_party))
                ids = [c["id"] for c in cards_of_party][:3]
                if not step["gstin"]:
                    goods = [g for g in m.get("goods") or [] if not step["topics"] or _covers_any(g, step["topics"])]
                    text = f"{ROLE_LABEL[role]}: {m.get('name')} ({docs})"
                    if goods:
                        text += f" - goods: {'; '.join(goods[:4])}"
                    claims.append(Claim(text + ".", ids))
                    answered_any = True
                    continue
                own = [c for c in cards_of_party if c["meta"].get("gstin")]
                if own:
                    claims.append(Claim(f"GSTIN printed for {ROLE_LABEL[role].lower()} {m.get('name')} on {docs}: "
                                        f"{_gstin_phrase(own[0]['meta'])}.", [own[0]["id"]]))
                    answered_any = True
                    continue
                reg = [c for c in cards if c["meta"].get("role") == "gst_registrant"
                       and _norm_name(c["meta"].get("name")) == _norm_name(m.get("name")) and c["meta"].get("gstin")]
                if reg:
                    r = reg[0]
                    claims.append(Claim(
                        f"{docs} names {m.get('name')} as {ROLE_LABEL[role].lower()} but prints no GSTIN for it. "
                        f"A separate GST registration record for the registrant {r['meta']['name']} (the same legal "
                        f"name) lists GSTIN {_gstin_phrase(r['meta'])}.", ids + [r["id"]]))
                    answered_any = True
                else:
                    gaps.append(f"No GSTIN for {ROLE_LABEL[role].lower()} {m.get('name')} appears in the indexed "
                                f"documents ({docs} names it without a GSTIN).")
                    claims.append(Claim(f"{docs} names {m.get('name')} as {ROLE_LABEL[role].lower()} without a GSTIN.",
                                        ids, role="gap"))
    if not answered_any:
        return ProviderAnswer("not_found", [c for c in claims if c.role == "gap"], " ".join(gaps))
    return ProviderAnswer("answered", claims, " ".join(gaps))


def _covers_any(text: str, topics: list[str]) -> bool:
    words = set(_words(text))
    return any(_covers(t, words) for t in topics)


# ------------------------------------------------------------------ passage mode


LABEL_LINE = re.compile(r"^[A-Z][\w /()&.-]{0,40}:\s")


def _sentences(e: dict) -> list[str]:
    """Lines are re-joined only where prose wrapped (the line does not end a sentence and the
    next is not a 'Label: value' line); then split at sentence ends."""
    lines = e["text"].split("\n")
    if e["kind"] in ("clause", "text") and len(lines) > 1:
        lines = lines[1:]  # the first line is the heading (kept as section context)
    blocks, cur = [], ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if cur and not re.search(r"[.;:!?]$", cur) and not LABEL_LINE.match(line):
            cur += " " + line
        else:
            if cur:
                blocks.append(cur)
            cur = line
    if cur:
        blocks.append(cur)
    out = []
    for b in blocks:
        out += [p.strip() for p in re.split(r"(?<=[.;])\s+(?=[A-Z0-9“\"(])", b) if len(p.strip()) > 8]
    return out


UNIT = re.compile(r"(day|week|month|year|hour)", re.I)


def _units(values: set[str]) -> set[str]:
    return {m.group(1).lower() for v in values for m in [UNIT.search(v)] if m}


def _attribute(words: list[str]) -> tuple[str | None, re.Pattern | None, list[str]]:
    for kind, triggers, pattern in ATTRIBUTES:
        hit = [i for i, w in enumerate(words) if w in triggers]
        if hit:
            i = hit[0]
            qualifiers = [w for w in words[max(0, i - 2): i] if w not in STOPWORDS and w not in triggers]
            return kind, pattern, (qualifiers if kind in QUALIFIED else [])
    return None, None, []


def passage_answer(question: str, evidence: list[dict]) -> ProviderAnswer:
    from app.indexing.embed import get_embedder

    words = _words(question)
    kind, pattern, qualifiers = _attribute(words)
    triggers = next((t for k, t, _ in ATTRIBUTES if k == kind), set())
    focus = [w for w in dict.fromkeys(words) if w not in STOPWORDS and w not in triggers and len(w) > 2]

    # a question naming an identifier (invoice no., GSTIN, case id) is answered from evidence
    # that contains it, when there is any
    from app.retrieval.search import identifiers

    ids = [i.lower() for i in identifiers(question)]
    # "Which entries list GSTIN X?" asks for the records holding X (X follows the asked-for
    # word); "What is the policy number for shipment X?" asks for a different value about X.
    lookup = kind is None or any(re.search(rf"\b(gstin|number|no|id|reference|code)\.?\s*:?\s*{re.escape(i)}\b",
                                           question.lower()) for i in ids)
    if ids:
        named = [e for e in evidence if any(i in (e["text"] + " " + e.get("context", "")).lower() for i in ids)]
        evidence = named or evidence
    cands = []  # (evidence, sentence, retrieval position)
    for pos, e in enumerate(evidence):
        for s in _sentences(e):
            cands.append((e, s, pos))
    # focus words that occur nowhere in the evidence cannot discriminate between passages
    vocabulary = set(_words(" ".join(e["text"] + " " + (e.get("section") or "") + " " + e.get("context", "")
                                     for e in evidence)))
    missing = [t for t in focus if not _covers(t, vocabulary)]
    focus = [t for t in focus if t not in missing]
    if not cands or not focus:
        return ProviderAnswer("not_found", explanation="No evidence passage addresses the question.")
    # "Who is the CEO of <party>?": with no value type to check, if the only words the evidence
    # covers are a party's name or role, the asked-for detail itself is stated nowhere; quoting
    # the party's fact would not answer the question.
    detail = [t for t in missing if t not in ROLE_OF and t not in VERB_ROLE_OF]  # "supply" is not a detail
    if kind is None and detail and not ids:
        names = " ".join((e.get("meta") or {}).get("name") or "" for e in evidence if e["kind"] == "fact_card")
        party_words = set(ROLE_OF) | set(VERB_ROLE_OF) | set(_words(names))
        if all(_covers(t, party_words) for t in focus):
            return ProviderAnswer("not_found", explanation=f"The documents name the party but no passage states "
                                                           f"the requested detail ({', '.join(detail)}).")
    emb = get_embedder()
    qv = emb.query(question)
    svs = emb.passages([s for _, s, _ in cands])

    def cos(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))

    scored = []
    for (e, s, pos), v in zip(cands, svs, strict=True):
        scope_words = set(_words(s + " " + (e.get("section") or "") + " " + e.get("context", "")))
        cov = sum(_covers(t, scope_words) for t in focus) / len(focus)
        names_id = bool(ids) and any(i in s.lower() for i in ids)
        has_kind = bool(pattern.search(s)) if pattern else True
        if kind == "duration" and not LIMIT_CUE.search(s):
            has_kind = False  # a duration that is not a time limit ("delay: 2 hours") does not answer a deadline
        qual_ok = all(_covers(q, set(_words(s))) for q in qualifiers)
        if names_id and lookup and kind in (None, "identifier"):
            has_kind = qual_ok = True  # "which entries list GSTIN X?" -> the rows that contain X
        sim = cos(qv, v)
        prior = 1.0 / (1 + pos)  # the retrieval rank of the evidence item the sentence comes from
        scored.append({"e": e, "s": s, "cov": cov, "sim": sim, "kind": has_kind, "qual": qual_ok,
                       "score": 0.5 * sim + 0.3 * cov + 0.2 * prior})
    scored.sort(key=lambda x: -x["score"])

    answers = [x for x in scored if x["kind"] and x["qual"] and x["cov"] >= 0.5]
    if ids and lookup and kind in (None, "identifier"):
        # every record naming the identifier is part of the answer, not a "different value"
        rows = [x for x in answers if any(i in x["s"].lower() for i in ids)]
        if rows:
            seen, claims = set(), []
            for x in rows:
                if x["s"] not in seen and len(claims) < 6:
                    seen.add(x["s"])
                    claims.append(Claim(f"“{x['s']}”", [x["e"]["id"]]))
            return ProviderAnswer("answered", claims)
    qualifiers_found = [x for x in scored if NEGATED_STATEMENT.search(x["s"]) and x["cov"] >= 0.25 and x["sim"] >= 0.6]
    if not answers:
        # e.g. "Does the notice state a deadline?" -> the notice says it does not state one
        usable = [q for q in qualifiers_found if kind is None or any(t in _words(q["s"]) for t in triggers)]
        if usable:
            q = usable[0]
            claims = [Claim(f"“{q['s']}”", [q["e"]["id"]], "qualifier")] + _referral(q)
            return ProviderAnswer("answered", claims, "The evidence states what this document does not establish; "
                                  "no passage in the retrieved evidence gives the value itself.")
        return ProviderAnswer("not_found", explanation="No evidence passage contains the requested information.")

    best = answers[0]
    claims = [Claim(f"“{best['s']}”", [best["e"]["id"]])]
    used = {best["s"]}
    # precedence / scope sentences in the same evidence item
    for s in _sentences(best["e"]):
        if s not in used and PRECEDENCE.search(s):
            claims.append(Claim(f"“{s}”", [best["e"]["id"]], "qualifier"))
            used.add(s)
    # statements elsewhere that a document does not state/change this (other documents first)
    others = sorted(qualifiers_found, key=lambda q: q["e"]["document_id"] == best["e"]["document_id"])
    for q in [q for q in others if q["e"]["id"] != best["e"]["id"]][:2]:
        if q["s"] not in used:
            claims.append(Claim(f"“{q['s']}”", [q["e"]["id"]], "qualifier"))
            used.add(q["s"])
            for r in _referral(q):
                claims.append(r)
                used.add(r.text)
    # other passages giving a different value of the same kind
    related = []
    if pattern:
        main_values = {m.group(0).lower() for m in pattern.finditer(best["s"])}
        main_units = _units(main_values)
        for x in answers[1:] + [y for y in scored if y["kind"] and y["cov"] >= 0.34 and y not in answers]:
            vals = {m.group(0).lower() for m in pattern.finditer(x["s"])}
            if x["s"] in used or not vals or vals & main_values or x["sim"] < 0.6:
                continue
            if main_units and not (_units(vals) & main_units):
                continue  # "2 hours" of delay is not an alternative to a deadline in days
            related.append(x)
            used.add(x["s"])
            if len(related) == 2:
                break
    for x in related:
        claims.append(Claim(f"Different value elsewhere: “{x['s']}”", [x["e"]["id"]], "related"))
    resolved = any(PRECEDENCE.search(c.text) for c in claims)
    status = "conflict" if related and not resolved else "answered"
    explanation = ""
    if related and resolved:
        explanation = "The evidence states which provision applies (see the quoted precedence language)."
    elif related:
        explanation = "The evidence gives different values and does not say which one prevails."
    return ProviderAnswer(status, claims, explanation)


def _referral(q: dict) -> list[Claim]:
    """The sentence right after a qualifier when it points elsewhere ("Consult the schedule ...")."""
    sents = _sentences(q["e"])
    i = sents.index(q["s"]) if q["s"] in sents else -1
    if 0 <= i < len(sents) - 1 and REFERRAL.match(sents[i + 1]):
        return [Claim(f"“{sents[i + 1]}”", [q["e"]["id"]], "qualifier")]
    return []


def answer(question: str, evidence: list[dict]) -> ProviderAnswer:
    if not evidence:
        return ProviderAnswer("not_found")
    party = party_answer(question, evidence)
    if party is not None:
        return party
    return passage_answer(question, evidence)


__all__ = ["answer", "NOT_FOUND"]
