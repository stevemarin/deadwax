"""Uploaded photo handling: decode (incl. iPhone HEIC), fix rotation, strip metadata.

Photos are re-encoded as JPEG without EXIF so GPS location never gets stored.
The full-resolution image is kept (it's what crops and extraction work from)
plus a small thumbnail for lists.

Crops (a cover, a label) are kept *next to* the original, never instead of it:
`<id>_crop.jpg` plus a thumbnail made from the crop. Claude always reads originals,
so a crop that's slightly off can't hide a detail. Crop boxes come from the
extraction step (suggested), the group-photo detector, or the user.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

THUMB_SIZE = 640
MAX_SIDE = 6000  # 48 MP iPhone shots are 8064 px; this is plenty for crops


class BadImage(ValueError):
    pass


def save_upload(data: bytes, full_path: Path, thumb_path: Path) -> tuple[int, int]:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)  # apply rotation, then drop EXIF
    except Exception as e:  # PIL raises a variety of errors for junk input
        raise BadImage(f"not a readable image: {e}") from e
    img = img.convert("RGB")
    if max(img.size) > MAX_SIDE:
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    img.save(full_path, "JPEG", quality=92, optimize=True)  # no exif= -> stripped
    thumb = img.copy()
    thumb.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    thumb.save(thumb_path, "JPEG", quality=82, optimize=True)
    return img.size


def normalize_box(r: dict | None, min_side: float = 0.03) -> dict | None:
    """A model- or user-supplied box -> {x0,y0,x1,y1} in 0..1 (ordered, clamped),
    or None if it's unusable."""
    if not r:
        return None
    try:
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(r[k]))) for k in ("x0", "y0", "x1", "y1"))
    except (KeyError, TypeError, ValueError):
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    if x1 - x0 < min_side or y1 - y0 < min_side:
        return None
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def box_pixels(box: dict, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """0..1 box -> pixel box, clamped and at least 1 px."""
    w, h = size
    x0 = max(0, min(w - 1, round(box["x0"] * w)))
    y0 = max(0, min(h - 1, round(box["y0"] * h)))
    x1 = max(x0 + 1, min(w, round(box["x1"] * w)))
    y1 = max(y0 + 1, min(h, round(box["y1"] * h)))
    return x0, y0, x1, y1


def save_crop(full_path: Path, box: dict, crop_path: Path, thumb_path: Path) -> tuple[int, int]:
    """Write the cropped image and a thumbnail of it; returns the crop's size."""
    with Image.open(full_path) as src:
        img = src.crop(box_pixels(box, src.size))
    img.save(crop_path, "JPEG", quality=92, optimize=True)
    _thumb(img, thumb_path)
    return img.size


def clear_crop(full_path: Path, crop_path: Path, thumb_path: Path) -> None:
    """Back to the whole photo: drop the crop file, thumbnail from the original."""
    crop_path.unlink(missing_ok=True)
    with Image.open(full_path) as src:
        _thumb(src, thumb_path)


def cut_out(group_path: Path, box: dict, full_path: Path, thumb_path: Path) -> tuple[int, int]:
    """One record out of a group photo, saved as that record's own photo."""
    with Image.open(group_path) as src:
        img = src.crop(box_pixels(box, src.size))
    img.save(full_path, "JPEG", quality=92, optimize=True)
    _thumb(img, thumb_path)
    return img.size


def _thumb(img: Image.Image, thumb_path: Path) -> None:
    t = img.convert("RGB")
    t.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    t.save(thumb_path, "JPEG", quality=82, optimize=True)
