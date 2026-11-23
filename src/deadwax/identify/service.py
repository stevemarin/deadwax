"""Identify collection items: read the photos once (Claude), then match locally.

Two steps, deliberately apart:

- `read_items` sends photos to Claude — once, right after the covers are photographed
  (fronts and backs of a whole batch in one request), or again only when asked (a
  label photo added because the covers had no text, or "read the photos again").
  The reading is kept on the item.
- `identify` never calls Claude. It reads barcodes (zxing, local), takes the stored
  reading and the runouts you typed, and matches them against the Discogs data:
  ranked candidates, pressing groups, and a question picked from the data when
  pressings need telling apart. So typing runouts, answering questions, or running
  it again costs nothing.

`read_items` returns the Claude calls it made (stage, model, usage) for the caller
to log; they aren't part of what gets stored.
"""

from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path

from deadwax.api.discogs_db import DiscogsDB, NotBuilt

from . import barcodes, extract, levels, pressings
from .match import Evidence, assess, funnel, match

ROLE_LABELS = {
    "front": "front cover",
    "back": "back cover",
    "gatefold": "gatefold / inside of the sleeve",
    "inner": "inner sleeve",
    "insert": "fold-out / insert",
    "other": "other",
    **{f"label_{s}": f"record label, side {s.upper()}" for s in "abcdef"},
    **{f"runout_{s}": f"runout groove (dead wax), side {s.upper()}" for s in "abcdef"},
}

# What Claude reads: covers and labels. Dead wax, inner sleeves, inserts and posters are
# kept for refining and never sent (docs/plan-covers-first-2026-11-22.md): dead wax rarely
# reads well, and the rest doesn't say which album or pressing it is.
READ_ROLES = frozenset({"front", "back", *(f"label_{s}" for s in "abcdef")})

CANDIDATES = 150  # kept on the result: enough for the questions to narrow a big album
FOUND_SCORE = 30  # e.g. artist + title, or the catalog number: the covers were enough


def _photos(item: dict, photo_path) -> list[tuple[str, str, Path]]:
    return [(p["id"], p["role"], Path(photo_path(item["id"], p["id"]))) for p in item["photos"]]


def readable(photos: list[dict]) -> list[dict]:
    """The photos a reading sends, in order (extraction numbers them 1..n in this order)."""
    return [p for p in photos if p["role"] in READ_ROLES]


def read_items(
    items: list[dict], photo_path, *, claude_client=None
) -> tuple[list[dict | None], list[dict], str | None]:
    """Read each item's photos with Claude, all items in as few requests as possible.
    Returns (reading per item or None, calls made, error message or None)."""
    if not items:
        return [], [], None
    if claude_client is None and not extract.available():
        return [None] * len(items), [], "photo reading is off (no ANTHROPIC_API_KEY)"
    photos = [
        [(p["role"], Path(photo_path(it["id"], p["id"]))) for p in readable(it["photos"])]
        for it in items
    ]
    # a record with nothing to read (only dead wax or inserts) isn't sent at all
    sent = [i for i, ps in enumerate(photos) if ps]
    datas: list[dict | None] = [None] * len(items)
    if not sent:
        return datas, [], None
    try:
        if len(sent) == 1:
            ex = extract.extract(photos[sent[0]], ROLE_LABELS, client=claude_client)
            got: list[dict | None] = [ex.data]
            done = [ex]
        else:
            got, done = extract.extract_many(
                [photos[i] for i in sent], ROLE_LABELS, client=claude_client
            )
    except Exception as e:  # network, refusal, schema: matching still works without it
        return [None] * len(items), [], f"reading the photos failed: {e}"
    for i, d in zip(sent, got):
        datas[i] = d
    calls = [{"stage": "extract", "model": x.model, "usage": x.usage} for x in done]
    stamped = [
        {**d, "_read": {"at": time.time(), "photo_ids": [p["id"] for p in readable(it["photos"])]}}
        if d is not None
        else None
        for d, it in zip(datas, items)
    ]
    return stamped, calls, None


def identify(
    item: dict,
    photo_path,
    discogs: DiscogsDB,
    *,
    reading: dict | None = None,
    preferred_countries: list[str] | tuple[str, ...] = (),
) -> dict:
    """Match the item from barcodes, its reading (`reading`, else the one stored on
    the item) and typed runouts. No Claude calls."""
    started = time.time()
    previous = item.get("identify") or {}
    extraction = reading if reading is not None else previous.get("extraction")
    result: dict = {"ran_at": started, "warnings": [], "extraction": extraction}

    photos = _photos(item, photo_path)
    reads = barcodes.read_photos([(pid, path) for pid, _, path in photos])
    result["barcodes"] = [
        {"text": r.text, "format": r.format, "photo_id": r.photo_id} for r in reads
    ]

    ev = Evidence.from_extraction(extraction, [r.text for r in reads])
    # Runouts you typed are the most reliable reading there is (photos of dead wax
    # rarely read well); they count like any other runout reading, side and all.
    ev.runouts += [(r.get("side"), r["text"]) for r in item.get("runouts") or [] if r.get("text")]
    result["candidates"] = []
    result["assessment"] = {"verdict": "none"}
    if ev.is_empty():
        if photos:
            result["warnings"].append("nothing identifying was read from the photos")
    else:
        try:
            with closing(discogs.connect()) as con:
                cands = match(con, ev, limit=CANDIDATES)
                result["assessment"] = assess(cands)
                result["funnel"] = funnel(con, ev, cands, result["assessment"])
            result["candidates"] = [
                {**c.summary, "score": c.score, "reasons": c.reasons} for c in cands
            ]
        except NotBuilt:
            result["warnings"].append("Discogs database isn't built yet; showing what was read")

    cands_out = result["candidates"]
    close = result["assessment"].get("release_ids") or []
    result["groups"] = pressings.groups([c for c in cands_out if c["id"] in set(close)])
    # album / edition / pressing: what the record can be kept as without anyone picking
    result["level"] = levels.assess(
        cands_out,
        printed_country=ev.country,
        readings=list(ev.runouts),
        preferred=preferred_countries,
    )
    result["narrow"] = (
        pressings.start(cands_out, close, skip=pressings.known_from(ev), readings=list(ev.runouts))
        if result["assessment"].get("verdict") in ("pressing", "ambiguous")
        else None
    )
    result["covers"] = covers_status(extraction, cands_out)
    result["seconds"] = round(time.time() - started, 1)
    return result


def covers_status(extraction: dict | None, candidates: list[dict]) -> dict:
    """Did the photos read so far say which album this is? 'found', 'needs_label' (no
    text worth matching — ask for a label photo), or 'unread' (nothing was read)."""
    if extraction is None:
        return {"status": "unread", "guess": None}
    found = bool(candidates) and candidates[0]["score"] >= FOUND_SCORE
    guess = extraction.get("cover_guess") or None
    if guess and not (guess.get("artist") or guess.get("title")):
        guess = None
    return {"status": "found" if found else "needs_label", "guess": guess}


def readings_of(item: dict) -> list:
    """(side, text) runout readings for an item, as `identify` scored them."""
    ev = Evidence.from_extraction((item.get("identify") or {}).get("extraction"))
    return ev.runouts + [
        (r.get("side"), r["text"]) for r in item.get("runouts") or [] if r.get("text")
    ]
