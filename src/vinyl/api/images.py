"""Uploaded photo handling: decode (incl. iPhone HEIC), fix rotation, strip metadata.

Photos are re-encoded as JPEG without EXIF so GPS location never gets stored.
The full-resolution image is kept (it's what crops and extraction work from)
plus a small thumbnail for lists.

Auto-cropping (cover squares, label circles) comes with the extraction step.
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
