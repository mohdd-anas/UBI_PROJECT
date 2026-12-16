"""Phase 3 output (stored layout JSON) rebuilt into rows and segments for structuring.

row      a visual row of the page (same reading-order rules as the transcription)
segment  a run of words within a row with no column gap: one cell / label / value
evidence where a value came from: page, line ids, bbox, the source text and its status
"""

from dataclasses import dataclass, field

from app.extraction.layout import order_into_rows, union
from app.extraction.model import Line, Word

STATUS_RANK = {"clear": 0, "uncertain": 1, "needs_review": 2, "illegible": 3}


def worst(statuses) -> str:
    statuses = list(statuses) or ["clear"]
    return max(statuses, key=lambda s: STATUS_RANK.get(s, 0))


@dataclass
class Evidence:
    page_no: int
    line_ids: list[str]
    bbox: tuple | None
    text: str
    status: str = "clear"

    def as_dict(self) -> dict:
        return {"page_no": self.page_no, "line_ids": self.line_ids, "bbox": list(self.bbox) if self.bbox else None,
                "text": self.text, "status": self.status}


@dataclass
class Segment:
    text: str  # raw words joined by spaces
    bbox: tuple
    line_id: str
    status: str
    words: list[Word]
    page_no: int
    table_id: str | None = None

    def evidence(self) -> Evidence:
        return Evidence(self.page_no, [self.line_id], self.bbox, self.text, self.status)

    @property
    def x0(self) -> float:
        return self.bbox[0]


@dataclass
class Row:
    page_no: int
    segments: list[Segment]
    index: int = 0

    @property
    def text(self) -> str:
        return "\t".join(s.text for s in self.segments)

    def evidence(self, segments: list[Segment] | None = None) -> Evidence:
        segs = segments or self.segments
        ids = list(dict.fromkeys(s.line_id for s in segs))
        return Evidence(self.page_no, ids, union(s.bbox for s in segs), " ".join(s.text for s in segs),
                        worst(s.status for s in segs))


@dataclass
class Page:
    page_no: int
    method: str
    quality: str
    width: float
    height: float
    rows: list[Row]
    tables: list[dict]
    lines_by_id: dict[str, Line] = field(default_factory=dict)


def _segments(line: Line, page_no: int) -> list[Segment]:
    words = sorted(line.words, key=lambda w: w.bbox[0])
    if not words:
        return []
    widths = sorted((w.bbox[2] - w.bbox[0]) / max(len(w.text), 1) for w in words)
    char_w = widths[len(widths) // 2] or 0.005
    groups, cur = [], [words[0]]
    for prev, w in zip(words, words[1:], strict=False):
        if w.bbox[0] - prev.bbox[2] > 3 * char_w:
            groups.append(cur)
            cur = []
        cur.append(w)
    groups.append(cur)
    out = []
    for g in groups:
        st = worst(w.status for w in g) if line.source == "ocr" else line.status
        out.append(Segment(" ".join(w.text for w in g), union(w.bbox for w in g), line.id, st, g, page_no,
                           line.table_id))
    return out


def load_page(row: dict) -> Page:
    """row: a document_pages record with page_no, method, width, height, layout."""
    layout = row["layout"] or {}
    lines = []
    for d in layout.get("lines", []):
        words = [Word(w["text"], tuple(w["bbox"]), w.get("confidence"), w.get("status", "clear")) for w in d["words"]]
        lines.append(Line(text=d["text"], bbox=tuple(d["bbox"]), source=d["source"], words=words,
                          confidence=d.get("confidence"), status=d.get("status", "clear"), id=d["id"],
                          display=d.get("display", ""), table_id=d.get("table_id")))
    rows = []
    for i, r in enumerate(order_into_rows(lines)):
        segs = [s for line in r for s in _segments(line, row["page_no"])]
        segs.sort(key=lambda s: s.bbox[0])
        rows.append(Row(row["page_no"], segs, i))
    return Page(row["page_no"], row["method"], layout.get("quality", "good"), row["width"], row["height"], rows,
                layout.get("tables", []), {l.id: l for l in lines})
