"""A dead-wax photo as a straight strip: the ring between the label and the grooves,
unwrapped so the text around the label runs in lines, with an optional copy where the
light is evened out.

Photos are taken with the label centred and the whole ring in frame (the add flow and
the record page say so). The label's edge gives the centre and the camera's tilt (its
circle seen as an ellipse); the ring is unwrapped from the label edge to 1.32 label
radii (a 12" label is r 50 mm, the lead-out groove r 60-65 mm).

The cleaned copy removes reflections without touching the strokes: saturated hot spots
(bigger than a stroke) are filled from around them, and the broad glow of a ceiling
light is subtracted as a background much wider than a stroke. The fill stays tight:
people hold the light close to the etching, so text sits right next to the glare.

Text runs both ways around a label (stamps often face it, hand etching often faces
out), so a strip is read as-is and turned over; the layout is 4 rows of a quarter turn.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

RING_OUT = 1.32  # ring's outer edge, in label radii
ROWS = 4


@dataclass
class Strip:
    raw: np.ndarray  # gray, ROWS rows of the unwrapped ring
    clean: np.ndarray
    label_radius: float  # px in the photo: small = taken from far away


def _label(gray: np.ndarray) -> tuple[tuple[float, float], tuple[float, float], float] | None:
    """The label's edge as an ellipse ((cx, cy), (axes), angle) in photo pixels."""
    h, w = gray.shape
    s = 1000 / max(h, w)
    small = cv2.medianBlur(cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), 5)
    m = min(small.shape)
    found = cv2.HoughCircles(
        small,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=m,
        param1=100,
        param2=40,
        minRadius=int(0.12 * m),
        maxRadius=int(0.6 * m),
    )
    if found is None:
        return None
    x, y, r0 = (float(v) / s for v in found[0][0])
    # the radius where brightness drops all the way round (median over angles ignores
    # glare and the spindle hole); the lip just outside the label is a thin highlight,
    # up and down again, so it loses to the label's sustained edge
    g = cv2.GaussianBlur(gray, (0, 0), 3).astype(np.float32)
    rs = np.arange(0.5 * r0, 1.4 * r0, max(1.0, r0 / 400))
    an = np.linspace(0, 2 * np.pi, 360, endpoint=False)
    xs, ys = x + np.outer(np.cos(an), rs), y + np.outer(np.sin(an), rs)
    ok = (xs >= 0) & (xs < w - 1) & (ys >= 0) & (ys < h - 1)
    vals = np.where(
        ok, g[np.clip(ys, 0, h - 1).astype(int), np.clip(xs, 0, w - 1).astype(int)], np.nan
    )
    rows = ok.mean(axis=1) > 0.9
    if rows.sum() < 40:
        rows = ok.mean(axis=1) > 0.6
    if not rows.any():
        return None
    profile = np.nanmedian(vals[rows], axis=0)
    k = max(2, int(0.03 * len(rs) / 0.9))
    drop = np.full(len(rs), -np.inf)
    drop[k:-k] = profile[: -2 * k] - profile[2 * k :]
    r = float(rs[int(np.argmax(drop))])
    # refine: the strongest radial edge near r along each ray, fitted with an ellipse
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)
    pts = []
    for a in np.linspace(0, 2 * np.pi, 720, endpoint=False):
        rr = np.arange(0.94 * r, 1.06 * r)
        px, py = (x + rr * np.cos(a)).astype(int), (y + rr * np.sin(a)).astype(int)
        inside = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        if inside.sum() < len(rr) * 0.9:
            continue
        px, py = px[inside], py[inside]
        radial = np.abs(gx[py, px] * np.cos(a) + gy[py, px] * np.sin(a))
        i = int(radial.argmax())
        if radial[i] > 20:
            pts.append((px[i], py[i]))
    if len(pts) < 60:
        return (x, y), (2 * r, 2 * r), 0.0
    (ex, ey), (a1, a2), ang = cv2.fitEllipse(np.array(pts, np.float32))
    return (ex, ey), (a1, a2), ang


def _circularize(gray: np.ndarray, ell) -> np.ndarray:
    """Stretch the label's ellipse back into a circle (undoes a mild camera tilt)."""
    (ex, ey), (a, b), ang = ell
    t = np.deg2rad(ang)
    rot = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
    m = rot @ np.diag([max(a, b) / a, max(a, b) / b]) @ rot.T
    off = np.array([ex, ey]) - m @ np.array([ex, ey])
    return cv2.warpAffine(
        gray, np.hstack([m, off[:, None]]), gray.shape[::-1], flags=cv2.INTER_CUBIC
    )


def _unwrap(gray: np.ndarray, cx: float, cy: float, r: float) -> np.ndarray:
    """The ring as a strip: x = angle (one turn), the label's edge along the top."""
    outer = RING_OUT * r
    radial = int(outer)
    polar = cv2.warpPolar(
        gray,
        (radial, int(2 * np.pi * r)),
        (cx, cy),
        outer,
        cv2.WARP_POLAR_LINEAR | cv2.INTER_CUBIC,
    )
    band = polar[:, int(radial / RING_OUT) :]
    return cv2.rotate(band, cv2.ROTATE_90_CLOCKWISE)


def deglare(strip: np.ndarray) -> np.ndarray:
    hot = (strip > np.percentile(strip, 99.0)).astype(np.uint8) * 255
    # only blobs wider than a stroke, grown a little: text right beside them stays
    blob = cv2.morphologyEx(
        hot, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))
    )
    blob = cv2.dilate(blob, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    filled = cv2.inpaint(strip, blob, 7, cv2.INPAINT_TELEA)
    background = cv2.GaussianBlur(cv2.medianBlur(filled, 41).astype(np.float32), (0, 0), 6)
    detail = cv2.GaussianBlur(filled.astype(np.float32) - background, (0, 0), 0.8)
    lo, hi = np.percentile(detail, (0.5, 99.7))
    return np.clip((detail - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)


def _rows(strip: np.ndarray, n: int = ROWS) -> np.ndarray:
    w = strip.shape[1] // n
    gap = np.full((6, w), 255, np.uint8)
    parts = []
    for i in range(n):
        parts += [strip[:, i * w : (i + 1) * w], gap]
    return np.vstack(parts[:-1])


def straighten(path: Path) -> Strip | None:
    """None when no label is found (photo not centred on the record)."""
    gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return None
    ell = _label(gray)
    if ell is None:
        return None
    (cx, cy), axes, _ = ell
    r = max(axes) / 2
    if r < 0.05 * min(gray.shape):
        return None
    strip = _unwrap(_circularize(gray, ell), cx, cy, r)
    return Strip(raw=_rows(strip), clean=_rows(deglare(strip)), label_radius=r)


def save(strip: Strip, raw_path: Path, clean_path: Path) -> None:
    for img, p in ((strip.raw, raw_path), (strip.clean, clean_path)):
        cv2.imwrite(str(p), img, [cv2.IMWRITE_JPEG_QUALITY, 88])


def load(path: Path) -> np.ndarray:
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"can't read {path}")
    return img
