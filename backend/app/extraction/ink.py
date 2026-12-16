"""Safety net for OCR pages: find ink that OCR did not turn into any word.

Tesseract can silently skip a handwritten mark, stamp or scribble (it returns no text,
so there is nothing with a low confidence to flag). We binarise the page, remove long
ruling lines (table borders), blank out every OCR word box, ignore solid filled areas
(dark header bands), and report remaining blobs of ink as "unread marks" for review. They are never transcribed.
"""

import numpy as np
from PIL import Image

CELL = 0.012  # grid cell size as a fraction of the page's long side (~3.5 mm on A4)
MIN_INK = 0.04  # a cell is "inked" when this share of its pixels is dark
MAX_INK = 0.75  # ...but a mostly-dark cell is a filled background (header band), not a pen mark
MIN_CELLS = 3  # ignore specks smaller than this many cells
LINE_RUN = 0.12  # a dark run this long (fraction of width/height) is a ruling line


def _remove_lines(dark: np.ndarray) -> np.ndarray:
    out = dark.copy()
    h, w = dark.shape
    for axis, length in ((1, int(w * LINE_RUN)), (0, int(h * LINE_RUN))):
        a = dark if axis == 1 else dark.T
        o = out if axis == 1 else out.T
        for i in range(a.shape[0]):
            row = a[i]
            if row.sum() < length:
                continue
            padded = np.concatenate(([0], row.astype(np.int8), [0]))
            edges = np.flatnonzero(np.diff(padded))
            for s, e in zip(edges[::2], edges[1::2], strict=False):
                if e - s >= length:
                    o[max(i - 2, 0): i + 3, s:e] = False  # the line plus a little thickness
    return out


def unread_ink_regions(img: Image.Image, word_boxes: list[tuple[float, float, float, float]]):
    """Returns normalised boxes of ink blobs not covered by any OCR word box."""
    gray = img.convert("L")
    scale = 1000 / max(gray.size)
    if scale < 1:
        gray = gray.resize((round(gray.width * scale), round(gray.height * scale)))
    arr = np.asarray(gray)
    h, w = arr.shape
    c = max(int(CELL * max(h, w)), 4)
    gh, gw = h // c, w // c
    if gh == 0 or gw == 0:
        return []
    raw = arr < 110

    def grid(mask: np.ndarray) -> np.ndarray:
        return mask[: gh * c, : gw * c].reshape(gh, c, gw, c).mean(axis=(1, 3))

    # Solid fills (dark header bands with white text) are background, not marks. Find them on
    # the raw image (line removal below would otherwise shred a band into fragments), then
    # exclude those cells and their neighbours.
    fill = grid(raw) > MAX_INK
    near_fill = fill.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            near_fill |= np.roll(np.roll(fill, dy, axis=0), dx, axis=1)

    dark = _remove_lines(raw)
    pad = 0.004
    for x0, y0, x1, y1 in word_boxes:
        dark[max(int((y0 - pad) * h), 0): int((y1 + pad) * h) + 1, max(int((x0 - pad) * w), 0): int((x1 + pad) * w) + 1] = False

    cells = (grid(dark) >= MIN_INK) & ~near_fill

    regions, seen = [], np.zeros_like(cells)
    for sy, sx in zip(*np.nonzero(cells), strict=False):
        if seen[sy, sx]:
            continue
        stack, members = [(sy, sx)], []
        seen[sy, sx] = True
        while stack:
            y, x = stack.pop()
            members.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < gh and 0 <= nx < gw and cells[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        if len(members) >= MIN_CELLS:
            ys, xs = [m[0] for m in members], [m[1] for m in members]
            regions.append((round(float(min(xs) * c / w), 4), round(float(min(ys) * c / h), 4),
                            round(float((max(xs) + 1) * c / w), 4), round(float((max(ys) + 1) * c / h), 4)))
    return regions
