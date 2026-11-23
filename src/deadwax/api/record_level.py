"""A record's level — album, edition or pressing — and the fields that go with it
(docs/plan-covers-first-2026-11-22.md, step 2).

Identification works out the level (`identify/levels.py`); this turns it into item
fields, so a record lands in the collection at whatever level its photos support without
anyone picking a release:

- **pressing**: `release_id` is the release; details are copied from it, as when you
  pick one yourself.
- **album / edition**: `release_id` stays empty (it means "this exact pressing");
  `album_release_id` is the release whose details stand in for it — the album's main
  release when it's vinyl, else the best contender (for an edition, its best entry).
  The year is the album's original year. An album shows no label or catalog number
  (its editions differ); an edition shows its own.

`level_by` says who decided: 'photos' (identification, redone on every run), 'you'
(picked a release) or 'discogs' (imported). Only 'photos' levels are ever recomputed.
"""

from __future__ import annotations

import json
from typing import Protocol

from deadwax.discogs import normalize as N
from deadwax.identify import levels

PHOTOS, YOU, DISCOGS = "photos", "you", "discogs"
# Display fields a level sets (and clears when identification no longer supports one).
DISPLAY = ("master_id", "artist", "title", "year", "released", "label", "catno", "tracks")


class Releases(Protocol):
    def release(self, release_id: int) -> dict | None: ...
    def master(self, master_id: int) -> dict | None: ...


def release_details(rel: dict) -> dict:
    """Fields copied from a Discogs release onto an item, so the collection lists,
    sorts and searches without the Discogs DB."""
    first_label = rel["labels"][0] if rel["labels"] else {}
    return dict(
        master_id=rel["master_id"],
        artist=rel["artists_display"],
        title=rel["title"],
        year=rel["year"],
        released=N.release_date(rel["released"], rel["year"]),
        label=first_label.get("name"),
        catno=first_label.get("catno"),
        tracks="\n".join(t["title"] for t in rel["tracks"] if t["title"]),
    )


def edition_of(rel: dict) -> dict:
    """The edition a chosen release belongs to (for a record whose release you picked)."""
    first_label = rel["labels"][0] if rel["labels"] else {}
    return {
        "label": first_label.get("name"),
        "catno": first_label.get("catno"),
        "country": rel.get("country"),
        "release_ids": [rel["id"]],
    }


def chosen(rel: dict, by: str) -> dict:
    """Level fields for a release picked by you (or imported from Discogs)."""
    return {
        "level": levels.PRESSING,
        "level_by": by,
        "level_note": "",
        "edition_json": json.dumps(edition_of(rel)),
        "album_release_id": None,
    }


def _shown_release(lvl: dict, db: Releases) -> tuple[int, dict] | None:
    """(release id, release) whose details stand in for the record."""
    if lvl["level"] == levels.PRESSING:
        order = [lvl["release_id"]]
    elif lvl["level"] == levels.EDITION:
        order = list(lvl["edition"]["release_ids"])
    else:
        master = db.master(lvl["master_id"]) if lvl.get("master_id") else None
        main = master and master.get("main_release_id")
        order = [*([main] if main else []), *lvl["release_ids"]]
    for rid in order:
        rel = db.release(rid)  # the serving copy only has vinyl: a CD main release isn't there
        if rel is not None:
            return rid, rel
    return None


def from_identification(lvl: dict | None, db: Releases) -> dict:
    """Item fields for an identification's level (`identify.level`). Without a level
    (nothing found, or several albums), the record goes back to draft and keeps only the
    note."""
    note = (lvl or {}).get("note") or ""
    if not lvl or not lvl.get("level"):
        return {
            **dict.fromkeys(DISPLAY),
            "status": "draft",
            "release_id": None,
            "album_release_id": None,
            "level": None,
            "level_by": None,
            "level_note": note,
            "edition_json": None,
            "match_confidence": None,
            "match_basis": None,
        }
    shown = _shown_release(lvl, db)
    if shown is None:  # the DB changed under the result; try again on the next run
        return {"level_note": note}
    rid, rel = shown
    out = {
        **release_details(rel),
        "status": "confirmed",
        "level": lvl["level"],
        "level_by": PHOTOS,
        "level_note": note,
        "edition_json": json.dumps(lvl["edition"]) if lvl.get("edition") else None,
    }
    if lvl["level"] == levels.PRESSING:
        checked = lvl.get("runouts_checked")
        return {
            **out,
            "release_id": rid,
            "album_release_id": None,
            "match_confidence": "high" if checked else "medium",
            "match_basis": (
                "Matched automatically from the photos and the runouts."
                if checked
                else "Matched automatically from the photos; the runouts weren't checked."
            ),
        }
    master = db.master(lvl["master_id"]) if lvl.get("master_id") else None
    if master and master.get("year"):
        out["year"] = master["year"]
        out["released"] = str(master["year"])
    if lvl["level"] == levels.ALBUM:
        out["label"] = out["catno"] = None  # its editions differ
    else:
        out["label"] = lvl["edition"]["label"]
        out["catno"] = lvl["edition"]["catno"]
    return {
        **out,
        "release_id": None,
        "album_release_id": rid,
        "match_confidence": None,
        "match_basis": None,
    }


def recomputable(item: dict) -> bool:
    """Should a new identification set this record's level? Not when you picked the
    release, it came from your Discogs collection, or you marked it unmatched."""
    if item.get("level_by") in (YOU, DISCOGS) or item.get("status") == "unmatched":
        return False
    # chosen before levels existed (the backfill gives it level_by first)
    return not (item.get("release_id") and item.get("level_by") is None)
