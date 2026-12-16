"""Extraction output model: what one page turns into.

Coordinates
-----------
Every bbox is [x0, y0, x1, y1] NORMALISED to 0..1, origin at the top-left of the page
image served by GET .../pages/{n}/image (i.e. after `rotation_applied` has been applied).
Multiply by the displayed image width/height to highlight a region; this is independent
of render resolution.

Status of a line / flagged region
---------------------------------
clear         text layer, or OCR with high confidence on every word
uncertain     OCR read it, but with low confidence: shown as [?text] in the transcription
illegible     too little confidence to read: shown as [illegible]; raw OCR kept in layout only
needs_review  an uncertain reading of something that matters (contains digits: amounts, IDs,
              dates, quantities) or two readers disagree: never trusted without a human
"""

from dataclasses import asdict, dataclass, field
from typing import Literal

Status = Literal["clear", "uncertain", "illegible", "needs_review"]
Source = Literal["text_layer", "ocr"]
BBox = tuple[float, float, float, float]

LAYOUT_SCHEMA = "practicedesk.page_layout/1"
COORDINATES = "bbox = [x0, y0, x1, y1] normalised 0..1, origin top-left of the page image after rotation_applied"


@dataclass
class Word:
    text: str
    bbox: BBox
    confidence: float | None = None  # OCR 0-100; None for text-layer words
    status: Status = "clear"


@dataclass
class Line:
    text: str  # raw text as read (OCR raw for OCR lines)
    bbox: BBox
    source: Source
    words: list[Word]
    confidence: float | None = None
    status: Status = "clear"
    id: str = ""
    display: str = ""  # text as it appears in the transcription (with [?..] / [illegible] markers)
    table_id: str | None = None
    alternatives: list[dict] = field(default_factory=list)  # e.g. a vision reading


@dataclass
class Cell:
    col: int
    text: str
    bbox: BBox | None


@dataclass
class TableRow:
    index: int
    kind: Literal["header", "item", "summary"]
    bbox: BBox | None
    cells: list[Cell]


@dataclass
class Table:
    id: str
    bbox: BBox
    source: Source
    header: list[str]
    rows: list[TableRow]
    n_cols: int
    continued_from: str | None = None  # "p{n}-t{k}" when the same header continues a table
    continues_on: str | None = None


@dataclass
class Flag:
    id: str
    line_id: str
    bbox: BBox
    status: Status
    reason: str
    raw_text: str
    confidence: float | None
    alternatives: list[dict] = field(default_factory=list)  # e.g. a vision reading of an unread mark


@dataclass
class PageWarning:
    code: str
    message: str


@dataclass
class PageExtraction:
    page_no: int
    width: float  # in page units of the served image (PDF points, or image pixels)
    height: float
    rotation_applied: int  # clockwise degrees applied before OCR / when serving the image
    method: Literal["text_layer", "ocr", "mixed"]
    lines: list[Line]
    tables: list[Table]
    flags: list[Flag]
    warnings: list[PageWarning]
    ocr_confidence: float | None
    transcription: str
    quality: Literal["good", "low"] = "good"  # "low": treat ALL OCR text on the page as unverified
    extract_ms: int = 0

    def layout_json(self) -> dict:
        return {
            "schema": LAYOUT_SCHEMA,
            "coordinates": COORDINATES,
            "lines": [asdict(line) for line in self.lines],
            "tables": [asdict(t) for t in self.tables],
            "flags": [asdict(f) for f in self.flags],
        }
