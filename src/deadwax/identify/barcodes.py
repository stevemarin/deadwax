"""Read retail barcodes (EAN/UPC) from photos — free, local, deterministic.

A clean barcode read usually identifies a release (or a handful of pressings)
on its own, so it runs before anything that costs money.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import zxingcpp
from PIL import Image, ImageOps

_FORMATS = [
    zxingcpp.BarcodeFormat.EAN13,
    zxingcpp.BarcodeFormat.UPCA,
    zxingcpp.BarcodeFormat.UPCE,
    zxingcpp.BarcodeFormat.EAN8,
]


@dataclass
class BarcodeRead:
    text: str  # digits as decoded (UPC-A comes back as 13-digit EAN)
    format: str
    photo_id: str


def read_image(img: Image.Image) -> list[tuple[str, str]]:
    """(text, format) for every valid retail barcode found. Tries the image as-is,
    then a contrast-boosted grayscale version (helps glare and faded print)."""
    found: dict[str, str] = {}
    for variant in (img, ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=2)):
        for r in zxingcpp.read_barcodes(variant, formats=_FORMATS):
            if r.valid and r.text:
                found.setdefault(r.text, str(r.format))
        if found:
            break
    return list(found.items())


def read_photos(photos: list[tuple[str, Path]]) -> list[BarcodeRead]:
    """photos: (photo_id, path). Returns unique barcodes with the first photo seen on."""
    out: dict[str, BarcodeRead] = {}
    for photo_id, path in photos:
        with Image.open(path) as img:
            for text, fmt in read_image(img.convert("RGB")):
                out.setdefault(text, BarcodeRead(text, fmt, photo_id))
    return list(out.values())
