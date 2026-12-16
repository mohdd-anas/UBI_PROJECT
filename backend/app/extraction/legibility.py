"""Deciding how far an OCR reading can be trusted. Never "corrects" text: it only labels it.

word:  confidence >= clear threshold and plausible text          -> clear
       punctuation-only token (/, |, -) not below illegible        -> clear (no content to misread)
       confidence <  illegible threshold                         -> illegible
       otherwise                                                 -> uncertain
line:  all words clear                                           -> clear
       illegible words make up >= half the characters            -> illegible
       a non-clear word contains a digit (amount, date, ID, qty) -> needs_review
       otherwise                                                 -> uncertain
"""

from app.config import get_settings
from app.extraction.model import Line, Status, Word


def _plausible(text: str) -> bool:
    """Pure punctuation (separators like / | -) carries no content and is fine; a token that
    mixes a few letters/digits with lots of symbols is typical OCR noise on handwriting."""
    t = text.strip()
    if not t:
        return False
    alnum = sum(ch.isalnum() for ch in t)
    return alnum == 0 or alnum / len(t) >= 0.5


def word_status(word: Word) -> Status:
    if word.confidence is None:
        return "clear"  # text layer: the characters are in the file, not recognised
    s = get_settings()
    if word.confidence < s.ocr_illegible_confidence:
        return "illegible"
    if not any(ch.isalnum() for ch in word.text):
        return "clear"
    if word.confidence >= s.ocr_clear_confidence and _plausible(word.text):
        return "clear"
    return "uncertain"


def classify_line(line: Line) -> Status:
    for w in line.words:
        w.status = word_status(w)
    nonclear = [w for w in line.words if w.status != "clear"]
    if not nonclear:
        return "clear"
    total = sum(len(w.text) for w in line.words) or 1
    if sum(len(w.text) for w in line.words if w.status == "illegible") / total >= 0.5:
        return "illegible"
    if any(any(ch.isdigit() for ch in w.text) for w in nonclear):
        return "needs_review"
    return "uncertain"


def display_text(line: Line) -> str:
    """Transcription text: clear words verbatim, uncertain as [?raw], illegible as [illegible]
    (consecutive illegible words collapse into one marker)."""
    from app.extraction.layout import join_words

    if line.status == "illegible":
        return "[illegible]"
    shown: list[str] = []
    words = []
    for w in line.words:
        if w.status == "illegible":
            if shown and shown[-1] == "[illegible]":
                continue
            shown.append("[illegible]")
        elif w.status == "uncertain":
            shown.append(f"[?{w.text}]")
        else:
            shown.append(w.text)
        words.append(w)
    return join_words(words, shown)
