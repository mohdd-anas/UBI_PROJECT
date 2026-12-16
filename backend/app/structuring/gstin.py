"""GSTIN format checks. We NEVER rewrite a GSTIN: a value that breaks the format keeps its
raw text and is marked needs_review with the positions that look like OCR confusions.

Shape (15 chars): 2-digit state code (01-38, 97, 99) + PAN (5 letters, 4 digits, 1 letter)
+ entity number (1-9 or A-Z) + 'Z' + check character. The check character is verified with
the official mod-36 algorithm, but a mismatch is only informational: it cannot be an OCR
confusion on its own and sample/demo identifiers deliberately fail it.
"""

import re
from dataclasses import dataclass, field

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
SHAPE = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]")
CANDIDATE = re.compile(r"\b[0-9A-Z]{15}\b")
# Characters OCR swaps for one another: digit <-> letter look-alikes.
CONFUSABLE = {"0": "O", "O": "0", "D": "0", "1": "I", "I": "1", "L": "1", "5": "S", "S": "5",
              "8": "B", "B": "8", "2": "Z", "Z": "2", "6": "G", "G": "6"}
EXPECTED = ["digit"] * 2 + ["letter"] * 5 + ["digit"] * 4 + ["letter", "entity", "Z", "check"]


@dataclass
class GstinCheck:
    raw: str
    shape_ok: bool
    checksum_ok: bool | None
    problems: list[str] = field(default_factory=list)  # human readable, position-specific

    def as_dict(self) -> dict:
        return {"shape_ok": self.shape_ok, "checksum_ok": self.checksum_ok, "problems": self.problems}


def check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        p = ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return ALPHABET[(36 - total % 36) % 36]


def check(raw: str) -> GstinCheck:
    value = re.sub(r"\s", "", raw or "").upper()
    if len(value) != 15:
        return GstinCheck(raw, False, None, [f"expected 15 characters, found {len(value)}"])
    problems = []
    for i, (ch, want) in enumerate(zip(value, EXPECTED, strict=True), start=1):
        bad = (want == "digit" and not ch.isdigit()) or (want == "letter" and not ch.isalpha()) or (
            want == "Z" and ch != "Z") or (want == "entity" and ch == "0")
        if bad:
            hint = f" (looks like OCR confusion of '{ch}' and '{CONFUSABLE[ch]}')" if ch in CONFUSABLE else ""
            problems.append(f"position {i}: '{ch}' where a {want if want != 'Z' else 'letter Z'} is required{hint}")
    if value[:2].isdigit() and not (1 <= int(value[:2]) <= 38 or value[:2] in ("97", "99")):
        problems.append(f"state code {value[:2]} does not exist")
    shape_ok = not problems and bool(SHAPE.fullmatch(value))
    checksum_ok = check_char(value[:14]) == value[14] if shape_ok and all(c in ALPHABET for c in value) else None
    return GstinCheck(raw, shape_ok, checksum_ok, problems)
