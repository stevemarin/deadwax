"""Identify one collection item from its photos: barcodes -> Claude extraction -> match.

Each stage is optional and degrades gracefully: no API key means barcode-only;
no Discogs DB means you still get what was read off the photos. The result is
stored on the item so the page can show it without re-running (and re-paying).
"""

from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path

from vinyl.api.discogs_db import DiscogsDB, NotBuilt

from . import barcodes, compare, extract
from .match import Evidence, assess, match

ROLE_LABELS = {
    "front": "front cover",
    "back": "back cover",
    "gatefold": "gatefold / inner sleeve",
    "runout": "runout groove (dead wax)",
    "other": "other",
    **{f"label_{s}": f"record label, side {s.upper()}" for s in "abcdef"},
}


def identify(
    item: dict, photo_path, discogs: DiscogsDB, *, use_claude: bool = True, claude_client=None
) -> dict:
    """item: store item dict with photos. photo_path(item_id, photo_id) -> Path."""
    started = time.time()
    photos = [(p["id"], p["role"], Path(photo_path(item["id"], p["id"]))) for p in item["photos"]]
    result: dict = {"ran_at": started, "stages": {}, "warnings": []}

    reads = barcodes.read_photos([(pid, path) for pid, _, path in photos])
    result["barcodes"] = [
        {"text": r.text, "format": r.format, "photo_id": r.photo_id} for r in reads
    ]

    extraction = None
    if use_claude and (claude_client is not None or extract.available()):
        try:
            ex = extract.extract(
                [(role, path) for _, role, path in photos], ROLE_LABELS, client=claude_client
            )
            extraction = ex.data
            result["stages"]["extract"] = {"model": ex.model, **ex.usage}
        except Exception as e:  # network, refusal, schema: still return barcode results
            result["warnings"].append(f"photo extraction failed: {e}")
    elif use_claude:
        result["warnings"].append(
            "photo text extraction is off (no ANTHROPIC_API_KEY); matched on barcodes only"
        )
    result["extraction"] = extraction

    ev = Evidence.from_extraction(extraction, [r.text for r in reads])
    result["candidates"] = []
    result["assessment"] = {"verdict": "none"}
    if ev.is_empty():
        result["warnings"].append("nothing identifying was read from the photos")
    else:
        try:
            with closing(discogs.connect()) as con:
                cands = match(con, ev)
            result["candidates"] = [
                {**c.summary, "score": c.score, "reasons": c.reasons} for c in cands
            ]
            result["assessment"] = assess(cands)
        except NotBuilt:
            result["warnings"].append("Discogs database isn't built yet; showing what was read")

    ids = compare.needs_compare(result["assessment"], result["candidates"])
    claude_ok = use_claude and (claude_client is not None or extract.available())
    if ids and claude_ok:
        state = {"candidate_ids": ids, "answers": []}
        result["compare"] = run_compare(
            item,
            photo_path,
            discogs,
            extraction,
            state,
            claude_client=claude_client,
            warnings=result["warnings"],
        )
    result["seconds"] = round(time.time() - started, 1)
    return result


def run_compare(
    item: dict,
    photo_path,
    discogs: DiscogsDB,
    extraction: dict | None,
    state: dict,
    *,
    claude_client=None,
    warnings: list[str] | None = None,
) -> dict:
    """(Re)run the Claude comparison over state['candidate_ids'] with any answers so far."""
    photos = [(p["role"], Path(photo_path(item["id"], p["id"]))) for p in item["photos"]]
    try:
        with closing(discogs.connect()) as con:
            dossiers = compare.candidate_dossiers(con, state["candidate_ids"])
        out = compare.compare(
            photos,
            ROLE_LABELS,
            dossiers,
            extraction,
            state["candidate_ids"],
            state.get("answers"),
            client=claude_client,
        )
        return {**state, **out, "needs_rerun": False}
    except Exception as e:
        if warnings is not None:
            warnings.append(f"comparing candidates failed: {e}")
        return {**state, "error": str(e), "choice": None, "question": None, "needs_rerun": False}
