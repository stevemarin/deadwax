"""Find each record in a group photo locally (OpenCV), so nothing goes to Claude until
the batch's photos are all in and read together.

Two layouts, both on a floor (carpet, table):
- records out of their sleeves: black discs. Vinyl is far darker than any floor, so the
  discs are dark circles (Hough on the dark mask finds them even where they touch); each
  label is the middle third of its disc (a 12" label is 100 mm on a 302 mm disc).
- sleeves: squares that often touch. "Not floor" is colour unlike the photo's border *or*
  texture unlike carpet speckle (a beige cover on beige carpet differs in texture); a
  block of touching covers is cut where a straight edge runs along nearly its whole
  length (artwork lines rarely do).

`find` says how sure it is: boxes of one size and roughly square. When it isn't, the
caller falls back to Claude (detect.py). Boxes are fractions of the photo, like
detect.py's, and the user checks them before anything is created.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

SIDE = 900  # working size: plenty for finding records, fast


@dataclass
class Found:
    records: list[dict]
    confident: bool
    kind: str  # "cover" or "label"


def _load(path: Path) -> np.ndarray:
    img = cv2.imread(str(path))
    if img is None:
        raise ValueError(f"can't read {path}")
    s = SIDE / max(img.shape[:2])
    return cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)


def _border(a: np.ndarray, b: int) -> np.ndarray:
    return np.concatenate(
        [
            a[:b].reshape(-1, *a.shape[2:]),
            a[-b:].reshape(-1, *a.shape[2:]),
            a[:, :b].reshape(-1, *a.shape[2:]),
            a[:, -b:].reshape(-1, *a.shape[2:]),
        ]
    )


def floor_mask(img: np.ndarray) -> np.ndarray:
    """255 where the photo looks like its border (the floor): close in colour after a blur
    that melts carpet texture, and with carpet-like fine texture."""
    h, w = img.shape[:2]
    b = max(4, int(0.02 * min(h, w)))
    lab = cv2.cvtColor(cv2.GaussianBlur(img, (0, 0), 4), cv2.COLOR_BGR2LAB).astype(np.float32)
    edge = _border(lab, b)
    ref = np.median(edge, axis=0)
    dist = np.linalg.norm(lab - ref, axis=2)
    spread = float(np.percentile(np.linalg.norm(edge - ref, axis=1), 90))
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    tex = cv2.blur(np.abs(gray - cv2.GaussianBlur(gray, (0, 0), 1.5)), (15, 15))
    t_lo, t_hi = np.percentile(_border(tex, b), (10, 90))
    floor = (dist < max(8.0, 1.3 * spread)) & (tex > 0.8 * t_lo) & (tex < 1.25 * t_hi)
    return cv2.medianBlur(floor.astype(np.uint8) * 255, 9)


def _fill_holes(mask: np.ndarray, max_frac: float) -> np.ndarray:
    cnts, hier = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = mask.copy()
    limit = max_frac * mask.shape[0] * mask.shape[1]
    for c, hh in zip(cnts, hier[0] if hier is not None else []):
        if hh[3] != -1 and cv2.contourArea(c) < limit:
            cv2.drawContours(out, [c], -1, 255, -1)
    return out


def _cuts(edges: np.ndarray, n: int, axis: int) -> tuple[list[int], float]:
    """n-1 cuts across a block (axis 0: vertical cuts), each where an edge runs along the
    largest share of the block's length near the even split. Returns the positions and
    the weakest share."""
    length = edges.shape[1 - axis]
    pos, shares = [], []
    for k in range(1, n):
        c = int(length * k / n)
        lo, hi = max(3, c - length // (5 * n)), min(length - 3, c + length // (5 * n))
        best = (0.0, c)
        for i in range(lo, hi):
            band = edges[:, i - 3 : i + 4] if axis == 0 else edges[i - 3 : i + 4, :]
            share = float(band.any(axis=1 - axis).mean())
            if share > best[0]:
                best = (share, i)
        pos.append(best[1])
        shares.append(best[0])
    return pos, min(shares) if shares else 1.0


def covers(img: np.ndarray) -> list[tuple[float, float, float, float]]:
    h, w = img.shape[:2]
    fg = 255 - floor_mask(img)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    fg = _fill_holes(fg, 0.2)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(fg)
    biggest = max([int(stats[i][4]) for i in range(1, n)] or [0])
    gray = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (0, 0), 1.5)
    gx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)) > 40
    gy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1)) > 40
    boxes = []
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in stats[i])
        if area < max(0.01 * h * w, 0.15 * biggest) or bw < 0.08 * w or bh < 0.08 * h:
            continue
        # the most covers the block splits into with every cut a long straight edge
        best: tuple = (1, 1, [], [], -1.0)
        for cols in range(1, 5):
            for rows in range(1, 5):
                aspect = (bw / cols) / (bh / rows)
                if not 0.75 < aspect < 1.33:
                    continue
                xs, sx = _cuts(gx[y : y + bh, x : x + bw], cols, 0)
                ys, sy = _cuts(gy[y : y + bh, x : x + bw], rows, 1)
                score = (cols * rows if min(sx, sy) > 0.65 else 0) + (
                    0.01 if abs(np.log(aspect)) < 0.1 else 0
                )
                if score > best[4]:
                    best = (cols, rows, xs, ys, score)
        cols, rows, xs, ys, _ = best
        xe, ye = [0, *xs, bw], [0, *ys, bh]
        for r in range(rows):
            for c in range(cols):
                boxes.append((x + xe[c], y + ye[r], x + xe[c + 1], y + ye[r + 1]))
    return [(a / w, b / h, c / w, d / h) for a, b, c, d in boxes]


def discs(img: np.ndarray) -> list[tuple[float, float, float]]:
    """(cx, cy, r) of each black disc, in pixels of `img`."""
    h, w = img.shape[:2]
    m = min(h, w)
    gray = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (0, 0), 3)
    _, dark = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    dark = cv2.morphologyEx(
        dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    )
    found = cv2.HoughCircles(
        cv2.GaussianBlur(dark, (0, 0), 2),
        cv2.HOUGH_GRADIENT_ALT,
        dp=1.5,
        minDist=0.1 * m,
        param1=100,
        param2=0.6,
        minRadius=int(0.06 * m),
        maxRadius=int(0.5 * m),
    )
    cands = (
        []
        if found is None
        else sorted((tuple(map(float, c)) for c in found[0]), key=lambda c: -c[2])
    )
    kept: list[tuple[float, float, float]] = []
    for cx, cy, r in cands:  # biggest first: a circle inside a kept one is its label's edge
        if any(np.hypot(cx - px, cy - py) < pr for px, py, pr in kept):
            continue
        ring = np.zeros_like(dark)
        cv2.circle(ring, (int(cx), int(cy)), int(r), 255, -1)
        cv2.circle(ring, (int(cx), int(cy)), int(0.45 * r), 0, -1)
        if (dark[ring > 0] > 0).mean() > 0.7:  # black vinyl between the label and the edge
            kept.append((cx, cy, r))
    if kept:  # one size of record per photo
        med = float(np.median([k[2] for k in kept]))
        kept = [k for k in kept if 0.75 * med < k[2] < 1.3 * med]
    return kept


def labels(img: np.ndarray) -> list[tuple[float, float, float, float]]:
    h, w = img.shape[:2]
    out = []
    for cx, cy, r in discs(img):
        lr = 0.36 * r  # the label (0.33 of the disc) with a little to spare
        out.append(((cx - lr) / w, (cy - lr) / h, (cx + lr) / w, (cy + lr) / h))
    return out


def _reading_order(boxes: list[tuple[float, float, float, float]]) -> list:
    """Rows top to bottom, left to right in a row (rows: centres within half a box)."""
    if not boxes:
        return []
    height = float(np.median([b[3] - b[1] for b in boxes]))
    rest = sorted(boxes, key=lambda b: (b[1] + b[3]) / 2)
    rows: list[list] = []
    for b in rest:
        cy = (b[1] + b[3]) / 2
        if rows and abs(cy - np.mean([(r[1] + r[3]) / 2 for r in rows[-1]])) < height / 2:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for row in rows for b in sorted(row, key=lambda b: b[0])]


def consistent(boxes: list[tuple[float, float, float, float]], aspect: float) -> bool:
    """One size of record, roughly square: what a correct find looks like. `aspect` is the
    photo's width / height (boxes are fractions of each)."""
    if not boxes:
        return False
    areas = [(b[2] - b[0]) * (b[3] - b[1]) for b in boxes]
    shapes = [(b[2] - b[0]) * aspect / (b[3] - b[1]) for b in boxes]
    return max(areas) / min(areas) < 1.8 and all(0.7 < s < 1.4 for s in shapes)


def find(path: Path, want: str | None = None) -> Found:
    """The records in a group photo. want: "label" (the discs photo), "cover", or None
    (either: discs are unmistakable, so they're tried first)."""
    img = _load(path)
    h, w = img.shape[:2]
    if want in (None, "label"):
        got = labels(img)
        if got or want == "label":
            boxes = _reading_order(got)
            return Found(_records(boxes, "label"), consistent(boxes, w / h), "label")
    boxes = _reading_order(covers(img))
    return Found(_records(boxes, "cover"), consistent(boxes, w / h), "cover")


def _records(boxes: list, kind: str) -> list[dict]:
    return [
        {
            "x0": round(max(0.0, x0), 4),
            "y0": round(max(0.0, y0), 4),
            "x1": round(min(1.0, x1), 4),
            "y1": round(min(1.0, y1), 4),
            "kind": kind,
            "artist": None,
            "title": None,
        }
        for x0, y0, x1, y1 in boxes
    ]
