"""Finding records in a group photo on the server (segment.py): covers on a carpet, some
touching; discs on a carpet, some touching. Synthetic photos, so the expected boxes are
known exactly."""

import cv2
import numpy as np

from deadwax.identify import segment


def carpet(h: int, w: int, seed: int = 1) -> np.ndarray:
    """Beige speckle, like the owner's carpet."""
    rng = np.random.default_rng(seed)
    base = np.full((h, w, 3), (150, 165, 175), np.float32)  # BGR beige-grey
    base += rng.normal(0, 14, (h, w, 1))
    return np.clip(base, 0, 255).astype(np.uint8)


def cover(side: int, seed: int) -> np.ndarray:
    """A sleeve: flat colour with some artwork (blocks and lines) inside."""
    rng = np.random.default_rng(seed)
    img = np.full((side, side, 3), rng.integers(30, 230, 3), np.uint8)
    for _ in range(6):
        x, y = rng.integers(0, side - side // 4, 2)
        s = int(rng.integers(side // 8, side // 3))
        cv2.rectangle(
            img, (int(x), int(y)), (int(x) + s, int(y) + s), rng.integers(0, 255, 3).tolist(), -1
        )
    return img


def test_touching_covers_in_a_grid(tmp_path):
    img = carpet(1200, 1600)
    side = 360
    want = []
    for r in range(2):
        for c in range(3):
            x, y = 220 + c * side, 200 + r * side  # touching: no gap between neighbours
            img[y : y + side, x : x + side] = cover(side, seed=10 * r + c)
            want.append((x / 1600, y / 1200, (x + side) / 1600, (y + side) / 1200))
    path = tmp_path / "fronts.jpg"
    cv2.imwrite(str(path), img)

    found = segment.find(path)
    assert found.kind == "cover" and found.confident
    got = [(r["x0"], r["y0"], r["x1"], r["y1"]) for r in found.records]
    assert len(got) == 6
    for g, w in zip(got, want):  # reading order: rows, then left to right
        assert all(abs(a - b) < 0.03 for a, b in zip(g, w)), (g, w)


def test_discs_their_labels(tmp_path):
    img = carpet(1200, 1600, seed=2)
    r = 250
    centres = [(400, 350), (895, 350), (400, 850), (900, 845)]  # some touching
    for cx, cy in centres:
        cv2.circle(img, (cx, cy), r, (18, 18, 20), -1)  # vinyl
        cv2.circle(img, (cx, cy), int(0.33 * r), (60, 60, 220), -1)  # red label
    path = tmp_path / "labels.jpg"
    cv2.imwrite(str(path), img)

    found = segment.find(path, want="label")
    assert found.kind == "label" and found.confident
    assert len(found.records) == 4
    for rec, (cx, cy) in zip(found.records, centres):
        mid = ((rec["x0"] + rec["x1"]) / 2 * 1600, (rec["y0"] + rec["y1"]) / 2 * 1200)
        assert abs(mid[0] - cx) < 15 and abs(mid[1] - cy) < 15
        # the box is the label (a third of the disc), not the whole disc
        assert 0.6 * r < (rec["x1"] - rec["x0"]) * 1600 < 0.9 * r


def test_a_plain_photo_finds_nothing_for_sure(tmp_path):
    path = tmp_path / "floor.jpg"
    cv2.imwrite(str(path), carpet(900, 1200, seed=3))
    found = segment.find(path)
    assert not found.confident
