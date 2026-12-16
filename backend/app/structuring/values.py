"""Parsing printed values without guessing. Money is Decimal, never float.

parse_amount("1,240.00") -> Decimal("1240.00");  "-94.00" / "(94.00)" -> negative
parse_amount("") / "—" / "TEA" -> None   (missing or unreadable is NOT zero)
parse_amount("0.00") -> Decimal("0.00") (a printed zero IS zero)
"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

CURRENCY_CODES = {"INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD", "JPY", "CHF", "CNY", "SAR"}
CURRENCY_SYMBOLS = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}

def _to_decimal(token: str) -> Decimal | None:
    t = token.strip()
    negative = t.startswith("(") and t.endswith(")")
    t = t.strip("()").replace(",", "").replace(" ", "")
    if t.startswith("-"):
        negative, t = True, t[1:]
    try:
        v = Decimal(t)
    except InvalidOperation:
        return None
    return -v if negative else v


def parse_amount(text: str | None) -> Decimal | None:
    """The single number in a money cell (currency codes/symbols allowed around it)."""
    if text is None:
        return None
    t = text.strip()
    for sym in CURRENCY_SYMBOLS:
        t = t.replace(sym, " ")
    t = re.sub(r"\b(?:%s)\b" % "|".join(CURRENCY_CODES), " ", t, flags=re.I).strip(" :")
    t = re.sub(r"^(?:rs\.?)\s*", "", t, flags=re.I)
    if not t or not re.fullmatch(r"\(?-?\s?[\d,]*\d(?:\.\d+)?\)?", t):
        return None
    if "," in t and not re.fullmatch(r"\(?-?\s?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)?", t):
        return None  # malformed grouping: do not guess
    return _to_decimal(t)


def parse_quantity(text: str | None) -> tuple[Decimal | None, str | None]:
    """'45 KG' -> (45, 'KG'); '3EA' -> (3, 'EA'); '12' -> (12, None); 'TEA' -> (None, None)."""
    if not text:
        return None, None
    m = re.fullmatch(r"\s*(-?[\d,]*\d(?:\.\d+)?)\s*([A-Za-z]{1,6}\.?)?\s*", text)
    if not m:
        return None, None
    return _to_decimal(m.group(1)), (m.group(2).rstrip(".").upper() if m.group(2) else None)


def parse_percent(text: str | None) -> Decimal | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%\s*", text or "")
    return Decimal(m.group(1)) if m else None


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
DATE_PATTERNS = [
    re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"),  # ISO
    re.compile(r"\b(\d{1,2})[\s-]+([A-Za-z]{3,9})[\s,-]+(\d{4})\b"),  # 02 DEC 2026, 14 March 2026
    re.compile(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b"),  # March 14, 2026
    re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b"),  # 01/10/2026 (day first)
]


def find_date(text: str) -> tuple[date | None, str | None, bool]:
    """First date in text -> (date, matched text, ambiguous). Numeric d/m/y is read day-first
    (Indian convention); it is reported ambiguous when both parts could be a month."""
    for i, pat in enumerate(DATE_PATTERNS):
        for m in pat.finditer(text):
            try:
                if i == 0:
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    return d, m.group(0), False
                if i == 1:
                    mon = _MONTHS.get(m.group(2)[:3].lower())
                    if mon:
                        return date(int(m.group(3)), mon, int(m.group(1))), m.group(0), False
                if i == 2:
                    mon = _MONTHS.get(m.group(1)[:3].lower())
                    if mon:
                        return date(int(m.group(3)), mon, int(m.group(2))), m.group(0), False
                if i == 3:
                    a, b = int(m.group(1)), int(m.group(2))
                    return date(int(m.group(3)), b, a), m.group(0), (a <= 12 and b <= 12 and a != b)
            except ValueError:
                continue
    return None, None, False


def currencies_in(text: str) -> list[str]:
    found = [c.upper() for c in re.findall(r"\b([A-Z]{3})\b", text) if c.upper() in CURRENCY_CODES]
    found += [code for sym, code in CURRENCY_SYMBOLS.items() if sym in text]
    return found


def money(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")
