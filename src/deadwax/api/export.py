"""Download your data: everything you've put in, in formats other tools can read.

A zip with:
- collection.csv  one row per record (spreadsheets, other cataloguing apps);
- collection.json the full records, including what was read from the photos;
- photos/<record>/<role>-<photo>.jpg  every original photo, and its crop if any.

Photos are stored without recompression (JPEGs don't shrink). Built in a temp file,
not memory: a collection's photos can be gigabytes.
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path

CSV_COLUMNS = [
    "id",
    "status",
    "artist",
    "title",
    "label",
    "catno",
    "year",
    "released",
    "release_id",
    "discogs_url",
    "match_confidence",
    "match_basis",
    "media_grade",
    "sleeve_grade",
    "purchase_price",
    "purchase_date",
    "value",
    "currency",
    "rating",
    "runouts",
    "notes",
    "photo_count",
    "created",
    "updated",
]


def _iso(ts: float | None) -> str:
    import datetime as dt

    return dt.datetime.fromtimestamp(ts, dt.UTC).isoformat(timespec="seconds") if ts else ""


def _csv(items: list[dict], currency: str) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for it in items:
        w.writerow(
            {
                **{k: it.get(k) for k in CSV_COLUMNS},
                "discogs_url": f"https://www.discogs.com/release/{it['release_id']}"
                if it.get("release_id")
                else "",
                "currency": currency,
                "runouts": " | ".join(f"{r['side']}: {r['text']}" for r in it.get("runouts") or []),
                "photo_count": len(it["photos"]),
                "created": _iso(it.get("created_at")),
                "updated": _iso(it.get("updated_at")),
            }
        )
    return buf.getvalue()


def build_zip(
    items: list[dict], user: dict, settings: dict, photo_path, crop_path, wants=()
) -> tempfile._TemporaryFileWrapper:
    """items: full store items. photo_path / crop_path: (item_id, photo_id) -> Path.
    Returns an open temp file positioned at 0; the caller closes it (deleting it)."""
    out = tempfile.NamedTemporaryFile(suffix=".zip")
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("collection.csv", _csv(items, settings.get("currency", "")))
        z.writestr(
            "collection.json",
            json.dumps(
                {
                    "account": {"email": user["email"], "created": _iso(user.get("created_at"))},
                    "settings": settings,
                    "records": [{k: v for k, v in it.items() if k != "user_id"} for it in items],
                    "wantlist": list(wants),
                },
                indent=1,
                ensure_ascii=False,
            ),
        )
        z.writestr(
            "README.txt",
            "Your Deadwax collection.\n\ncollection.csv - one row per record\n"
            "collection.json - everything, including what was read from your photos\n"
            "photos/ - your original photos, and crops (named ...-crop.jpg)\n",
        )
        for it in items:
            for p in it["photos"]:
                name = f"photos/{it['id']}/{p['role']}-{p['id']}"
                src: Path = photo_path(it["id"], p["id"])
                if src.is_file():
                    z.write(src, f"{name}.jpg", compress_type=zipfile.ZIP_STORED)
                crop: Path = crop_path(it["id"], p["id"])
                if p.get("crop") and crop.is_file():
                    z.write(crop, f"{name}-crop.jpg", compress_type=zipfile.ZIP_STORED)
    out.seek(0)
    return out
