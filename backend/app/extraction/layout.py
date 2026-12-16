"""Geometry helpers shared by the text-layer and OCR paths: normalised boxes, line building,
reading order and transcription rendering."""

from collections.abc import Iterable

from app.extraction.model import BBox, Line, Table, Word


def norm_box(x0: float, y0: float, x1: float, y1: float, width: float, height: float) -> BBox:
    def c(v: float) -> float:
        return round(min(max(v, 0.0), 1.0), 4)

    return (c(min(x0, x1) / width), c(min(y0, y1) / height), c(max(x0, x1) / width), c(max(y0, y1) / height))


def union(boxes: Iterable[BBox]) -> BBox:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def center(b: BBox) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def inside(b: BBox, region: BBox) -> bool:
    cx, cy = center(b)
    return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]


def join_words(words: list[Word], texts: list[str] | None = None) -> str:
    """Join words left to right; a wide horizontal gap (a column boundary) becomes a TAB so
    column order survives in the plain-text transcription."""
    texts = texts if texts is not None else [w.text for w in words]
    if not words:
        return ""
    widths = [(w.bbox[2] - w.bbox[0]) / max(len(w.text), 1) for w in words]
    char_w = sorted(widths)[len(widths) // 2] or 0.005
    out = texts[0]
    for prev, cur, t in zip(words, words[1:], texts[1:], strict=False):
        gap = cur.bbox[0] - prev.bbox[2]
        out += ("\t" if gap > 3 * char_w else " ") + t
    return out


def make_line(words: list[Word], source, confidence: float | None = None) -> Line:
    words = sorted(words, key=lambda w: w.bbox[0])
    return Line(text=join_words(words), bbox=union(w.bbox for w in words), source=source, words=words,
                confidence=confidence)


def order_into_rows(lines: list[Line]) -> list[list[Line]]:
    """Reading order: top-to-bottom visual rows, left-to-right within a row.

    A line joins a row when it overlaps the row's vertical band by at least half of the
    smaller height and does not overlap a line already in the row horizontally. This keeps table rows and
    label/value pairs together (column order preserved); the trade-off is that two prose
    columns side by side are read row by row."""
    rows: list[list[Line]] = []
    bands: list[tuple[float, float]] = []
    slope = estimate_skew(lines)  # scans are rarely perfectly straight

    def band(l: Line) -> tuple[float, float]:
        shift = slope * center(l.bbox)[0]
        return l.bbox[1] - shift, l.bbox[3] - shift

    for line in sorted(lines, key=lambda l: (sum(band(l)) / 2, l.bbox[0])):
        top_l, bottom_l = band(line)
        placed = False
        for k in range(len(rows) - 1, max(-1, len(rows) - 4), -1):  # only the last few rows can match
            top, bottom = bands[k]
            overlap = min(bottom, bottom_l) - max(top, top_l)
            if overlap >= 0.5 * min(bottom - top, bottom_l - top_l) and not any(
                _h_overlap(line.bbox, o.bbox) for o in rows[k]
            ):
                rows[k].append(line)
                bands[k] = (min(top, top_l), max(bottom, bottom_l))
                placed = True
                break
        if not placed:
            rows.append([line])
            bands.append((top_l, bottom_l))
    for row in rows:
        row.sort(key=lambda l: l.bbox[0])
    rows.sort(key=lambda r: min(l.bbox[1] for l in r))
    return rows


def estimate_skew(lines: list[Line]) -> float:
    """Median slope (dy/dx, normalised units) of word centres along multi-word lines; 0 for
    text-layer pages. Used only to group rows; stored boxes keep their true positions."""
    slopes = []
    for l in lines:
        if l.source != "ocr" or len(l.words) < 3:
            continue
        xs = [center(w.bbox)[0] for w in l.words]
        ys = [center(w.bbox)[1] for w in l.words]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        var = sum((x - mx) ** 2 for x in xs)
        if var > 1e-4:
            slopes.append(sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / var)
    if len(slopes) < 5:
        return 0.0
    m = sorted(slopes)[len(slopes) // 2]
    return m if abs(m) < 0.05 else 0.0


def _h_overlap(a: BBox, b: BBox) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.25 * min(a[2] - a[0], b[2] - b[0])


def render_transcription(rows: list[list[Line]], tables: list[Table]) -> str:
    """Plain-text page transcription in reading order. Lines inside a detected table are
    replaced by the table itself, rendered row by row as `| cell | cell |`."""
    items: list[tuple[float, str]] = []
    emitted: set[str] = set()
    by_id = {t.id: t for t in tables}
    for row in rows:
        free = [l for l in row if l.table_id is None]
        for l in row:
            if l.table_id and l.table_id not in emitted:
                emitted.add(l.table_id)
                items.append((by_id[l.table_id].bbox[1], render_table(by_id[l.table_id])))
        if free:
            items.append((min(l.bbox[1] for l in free), "\t".join(l.display or l.text for l in free)))
    for t in tables:  # a table with no text-layer lines matched (rare) is still emitted
        if t.id not in emitted:
            items.append((t.bbox[1], render_table(t)))
    items.sort(key=lambda x: x[0])
    return "\n".join(text for _, text in items)


def render_table(t: Table) -> str:
    out = [f"[table {t.id}" + (f", continues {t.continued_from}" if t.continued_from else "") + "]"]
    for r in t.rows:
        cells = ["" for _ in range(t.n_cols)]
        for c in r.cells:
            if 0 <= c.col < t.n_cols:
                cells[c.col] = c.text
        out.append("| " + " | ".join(cells) + " |" + ("  (summary)" if r.kind == "summary" else ""))
    return "\n".join(out)
