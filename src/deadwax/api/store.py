"""Your collection: items (records you've scanned) and their photos.

Kept in its own database (Postgres, or a SQLite file for a single user; see db.py)
so rebuilding the Discogs DB never touches it. An item starts as a 'draft' while
you take photos, and becomes 'confirmed' once it's matched to a Discogs release
(or 'unmatched' if you give up for now).

Search matches in Python over one user's records (see `search`): a collection is
hundreds to a few thousand records, so that's milliseconds, and it behaves the
same on both databases.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import unicodedata
import uuid
import zlib
from pathlib import Path

from deadwax.discogs import normalize as N

from .db import Database

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          TEXT PRIMARY KEY,
    status      TEXT NOT NULL DEFAULT 'draft',   -- draft | confirmed | unmatched
    release_id  INTEGER,                         -- Discogs release
    master_id   INTEGER,
    artist      TEXT,                            -- denormalized for fast listing
    title       TEXT,
    year        INTEGER,
    label       TEXT,
    catno       TEXT,
    notes       TEXT,
    released    TEXT,                            -- ISO date, as precise as known: 1969-09-26 / 1969-09 / 1969
    tracks      TEXT,                            -- track titles, one per line (for search)
    rating      INTEGER,                         -- yours: 1-5
    match_confidence TEXT,                       -- high | medium | low | NULL (unmeasured)
    match_basis TEXT,                            -- how the release was chosen, one sentence
    identify_json TEXT,                          -- last identification result
    identify_state TEXT,                         -- queued | running | done | failed (background runs)
    identify_error TEXT,
    capture_mode TEXT,                           -- quick | full: how it was photographed
    purchase_price {FLOAT},                         -- yours, in the collection's currency
    purchase_date TEXT,                          -- ISO date
    value       {FLOAT},                            -- yours: what you think it's worth (never fetched)
    media_grade TEXT,                            -- Goldmine: M NM VG+ VG G+ G F P
    sleeve_grade TEXT,
    source      TEXT,                            -- NULL: photographed here; discogs: imported
    discogs_instance_id INTEGER,                 -- imported: the Discogs collection entry
    discogs_release_id INTEGER,                  -- imported: the release Discogs said it was
    verified_at {FLOAT},                         -- imported: when photos confirmed/corrected it
    audit_result TEXT,                           -- confirmed | corrected
    runouts_json TEXT,                           -- typed by you: [{side: "A", text: "YEX 749-1 △"}]
    level       TEXT,                            -- album | edition | pressing (identify/levels.py)
    level_by    TEXT,                            -- photos (identification) | you | discogs (imported)
    level_note  TEXT,                            -- what's unresolved, in plain words ('' = nothing)
    edition_json TEXT,                           -- {label, catno, country, release_ids}
    album_release_id INTEGER,                    -- album/edition records: the release shown for them
    user_id     TEXT,                            -- owner (accounts.py)
    created_at  {FLOAT} NOT NULL,
    updated_at  {FLOAT} NOT NULL,
    deleted_at  {FLOAT}                             -- tombstone (see Store.delete_item)
);
CREATE TABLE IF NOT EXISTS photos (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    role        TEXT NOT NULL,   -- front | back | label_a | label_b | ... | runout | other
    width       INTEGER,
    height      INTEGER,
    crop_json   TEXT,                            -- {x0,y0,x1,y1 (0..1), kind, source: auto|user}
    created_at  {FLOAT} NOT NULL,
    deleted_at  {FLOAT}                             -- tombstone
);
CREATE INDEX IF NOT EXISTS ix_photos_item ON photos(item_id);
-- One row per Claude call, kept even when the item is deleted: the cost data that
-- scan-plan prices come from, and later the per-user scan meter.
CREATE TABLE IF NOT EXISTS api_calls (
    id          {SERIAL_PK},
    item_id     TEXT NOT NULL,
    stage       TEXT NOT NULL,                   -- extract | detect (compare: before 2026-11)
    model       TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd    {FLOAT},                            -- NULL: model not in the price table
    capture_mode TEXT,                           -- the item's mode at the time
    photo_count INTEGER,
    user_id     TEXT,
    at          {FLOAT} NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_api_calls_item ON api_calls(item_id);
-- Before accounts: one collection's settings. Copied to the owner's user_settings.
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id     TEXT NOT NULL,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS ix_items_user ON items(user_id);
CREATE INDEX IF NOT EXISTS ix_api_calls_user ON api_calls(user_id);
"""
# Columns added after the first release of the schema; older DBs get them on open.
LATER_COLUMNS = {
    "items": {
        "identify_json": "TEXT",
        "released": "TEXT",
        "tracks": "TEXT",
        "rating": "INTEGER",
        "match_confidence": "TEXT",
        "match_basis": "TEXT",
        "deleted_at": "FLOAT",
        "identify_state": "TEXT",
        "identify_error": "TEXT",
        "capture_mode": "TEXT",
        "purchase_price": "FLOAT",
        "purchase_date": "TEXT",
        "value": "FLOAT",
        "media_grade": "TEXT",
        "sleeve_grade": "TEXT",
        "user_id": "TEXT",
        "source": "TEXT",
        "discogs_instance_id": "INTEGER",
        "discogs_release_id": "INTEGER",
        "verified_at": "FLOAT",
        "audit_result": "TEXT",
        "runouts_json": "TEXT",
        "level": "TEXT",
        "level_by": "TEXT",
        "level_note": "TEXT",
        "edition_json": "TEXT",
        "album_release_id": "INTEGER",
    },
    "api_calls": {"user_id": "TEXT"},
    "photos": {"deleted_at": "FLOAT", "crop_json": "TEXT"},
}
# Columns that existed for a while and were removed; dropped (with their data) on open.
DROPPED_COLUMNS = ("price",)
# Searchable fields, in the order the UI offers them.
SEARCH_FIELDS = ("artist", "album", "song", "label", "catno", "notes")

ITEM_FIELDS = (
    "status",
    "release_id",
    "master_id",
    "artist",
    "title",
    "year",
    "label",
    "catno",
    "notes",
    "released",
    "tracks",
    "rating",
    "match_confidence",
    "match_basis",
    "capture_mode",
    "purchase_price",
    "purchase_date",
    "value",
    "media_grade",
    "sleeve_grade",
    "identify_state",
    "identify_error",
    "verified_at",
    "audit_result",
    "runouts_json",
    "level",
    "level_by",
    "level_note",
    "edition_json",
    "album_release_id",
)
# Cleared when a record is deleted (everything but id, status, owner and timestamps).
TOMBSTONE_CLEARS = (
    *(f for f in ITEM_FIELDS if f != "status"),
    "identify_json",
    "source",
    "discogs_release_id",
)  # discogs_instance_id stays: a re-import mustn't bring back what you deleted
CAPTURE_MODES = ("quick", "full")
GRADES = ("M", "NM", "VG+", "VG", "G+", "G", "F", "P")  # Goldmine, best first
# countries: preferred pressing countries, in order, comma-separated Discogs names
# ("US,Canada"): assumed when the photos don't say where a record was made (levels.py)
DEFAULT_SETTINGS = {"currency": "USD", "countries": ""}
# Internal columns the API never returns.
_PRIVATE = ("identify_json", "tracks", "deleted_at", "runouts_json", "edition_json")
ROLES = (
    "front",
    "back",
    "label_a",
    "label_b",
    "label_c",
    "label_d",
    "label_e",
    "label_f",
    "runout_a",
    "runout_b",
    "runout_c",
    "runout_d",
    "runout_e",
    "runout_f",
    "gatefold",
    "inner",
    "insert",
    "other",
)
# Photo roles that hold several photos; every other role holds one (a new upload replaces it).
# Dead wax takes several (different light, each part of the band) per side.
MULTI_ROLES = ("gatefold", "inner", "insert", "other", *(f"runout_{s}" for s in "abcdef"))
# Crop kinds: what the crop frames. Labels are round (the UI may mask them).
CROP_KINDS = ("cover", "label", "other")


class Store:
    def __init__(self, db: Database | Path, photo_dir: Path):
        """db: the collection database (a Path means a SQLite file there)."""
        self.db = db if isinstance(db, Database) else Database.sqlite(db)
        self.photo_dir = photo_dir
        photo_dir.mkdir(parents=True, exist_ok=True)
        with self.db.connect() as con:
            # older SQLite DBs: add new columns before the schema's indexes use them
            for table, later in LATER_COLUMNS.items():
                have = con.columns(table)
                if not have:
                    continue  # new table: the schema below creates it whole
                for col, kind in later.items():
                    if col not in have:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {con.type(kind)}")
            con.script(SCHEMA)
            con.execute("DROP TABLE IF EXISTS items_fts")  # search no longer uses SQLite FTS
            cols = con.columns("items")
            for col in DROPPED_COLUMNS:
                if col in cols:
                    con.execute(f"ALTER TABLE items DROP COLUMN {col}")
            # Release dates stored raw by older versions ('1969-09-00'), or only a year.
            for item_id, released, year in con.execute(
                "SELECT id, released, year FROM items WHERE released IS NOT NULL OR year IS NOT NULL"
            ).fetchall():
                date = N.release_date(released, year)
                if date != released:
                    con.execute("UPDATE items SET released=? WHERE id=?", (date, item_id))

    # -- items --------------------------------------------------------------
    def adopt_orphans(self, user_id: str) -> int:
        """Records from before accounts (no user) become `user_id`'s: the owner's
        existing collection. Also carries the old single-collection settings over."""
        with self.db.connect() as con:
            n = con.execute("UPDATE items SET user_id=? WHERE user_id IS NULL", (user_id,)).rowcount
            con.execute(
                "UPDATE api_calls SET user_id=(SELECT user_id FROM items WHERE items.id=api_calls.item_id) "
                "WHERE user_id IS NULL AND item_id IN (SELECT id FROM items)"
            )
            con.execute("UPDATE api_calls SET user_id=? WHERE user_id IS NULL", (user_id,))
            con.execute(
                "INSERT INTO user_settings(user_id, key, value) "
                "SELECT ?, key, value FROM settings WHERE true ON CONFLICT DO NOTHING",
                (user_id,),
            )
        return n

    def create_item(self, user_id: str, capture_mode: str | None = None) -> dict:
        now = time.time()
        item_id = uuid.uuid4().hex[:12]
        with self.db.connect() as con:
            con.execute(
                "INSERT INTO items(id, user_id, capture_mode, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (item_id, user_id, capture_mode, now, now),
            )
        item = self.get_item(item_id)
        assert item is not None  # just inserted
        return item

    def imported_instance_ids(self, user_id: str) -> set[int]:
        """Discogs collection entries already imported (deleted ones too)."""
        with self.db.connect() as con:
            return {
                r[0]
                for r in con.execute(
                    "SELECT discogs_instance_id FROM items "
                    "WHERE user_id=? AND discogs_instance_id IS NOT NULL",
                    (user_id,),
                )
            }

    def create_imported(self, user_id: str, created_at: float | None, **fields) -> str:
        """A record from a Discogs collection: matched to its release, not yet checked
        against photos (verified_at NULL)."""
        now = time.time()
        item_id = uuid.uuid4().hex[:12]
        allowed = {
            *ITEM_FIELDS,
            "source",
            "discogs_instance_id",
            "discogs_release_id",
        }
        fields = {k: v for k, v in fields.items() if k in allowed}
        cols = ["id", "user_id", "created_at", "updated_at", *fields]
        with self.db.connect() as con:
            con.execute(
                f"INSERT INTO items({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                (item_id, user_id, created_at or now, now, *fields.values()),
            )
        return item_id

    def get_item(self, item_id: str) -> dict | None:
        with self.db.connect() as con:
            row = con.execute(
                "SELECT * FROM items WHERE id=? AND deleted_at IS NULL", (item_id,)
            ).fetchone()
            if row is None:
                return None
            photos = con.execute(
                "SELECT * FROM photos WHERE item_id=? AND deleted_at IS NULL ORDER BY created_at",
                (item_id,),
            ).fetchall()
        d = dict(row)
        d.pop("deleted_at")
        d["identify"] = json.loads(d.pop("identify_json") or "null")
        d["runouts"] = json.loads(d.pop("runouts_json") or "[]")
        d["edition"] = json.loads(d.pop("edition_json") or "null")
        d.pop("tracks")
        return {**d, "photos": [self._photo(p) for p in photos]}

    def list_items(
        self, user_id: str, status: str | None = None, ids: list[str] | None = None
    ) -> list[dict]:
        """Summaries, newest change first; with `ids`, just those, in that order."""
        sql = """SELECT i.*, (SELECT p.id FROM photos p
                              WHERE p.item_id = i.id AND p.deleted_at IS NULL
                              ORDER BY p.role != 'front', p.created_at LIMIT 1) AS cover_id,
                            (SELECT p.crop_json FROM photos p
                              WHERE p.item_id = i.id AND p.deleted_at IS NULL
                              ORDER BY p.role != 'front', p.created_at LIMIT 1) AS cover_crop,
                            (SELECT count(*) FROM photos p
                              WHERE p.item_id = i.id AND p.deleted_at IS NULL) AS photo_count
                 FROM items i"""
        where, args = ["i.deleted_at IS NULL", "i.user_id = ?"], [user_id]
        if status:
            where.append("i.status = ?")
            args.append(status)
        if ids is not None:
            if not ids:
                return []
            where.append(f"i.id IN ({','.join('?' * len(ids))})")
            args += ids
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY i.updated_at DESC"
        with self.db.connect() as con:
            rows = con.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = {k: v for k, v in dict(r).items() if k not in _PRIVATE}
            d["identify_summary"] = _identify_summary(r["identify_json"])
            d["edition"] = json.loads(r["edition_json"] or "null")
            cover, crop = d.pop("cover_id"), d.pop("cover_crop")
            v = f"?v={zlib.crc32(crop.encode()):08x}" if crop and '"x0"' in crop else ""
            d["cover_thumb"] = f"/photos/{d['id']}/{cover}_thumb.jpg{v}" if cover else None
            out.append(d)
        if ids is not None:
            order = {item_id: n for n, item_id in enumerate(ids)}
            out.sort(key=lambda d: order[d["id"]])
        return out

    def search(
        self, user_id: str, q: str, field: str | None = None
    ) -> tuple[list[dict], dict[str, int]]:
        """Search one user's collection: matching item summaries (best match first,
        restricted to `field` if given) and how many items match in each field, so
        the UI can ask which one the user meant.

        Every word must match the start of a word (so it works while typing),
        ignoring case and accents. Without a field, words may match in different
        fields. A catalog-number-shaped query also matches the normalized catno
        ('sk-032', 'SK 032' and 'sk032' all find SK-032)."""
        counts = {f: 0 for f in SEARCH_FIELDS}
        words = _tokens(" ".join(re.findall(r"\w+", q)[:12]))
        if not words:
            return [], counts
        key = N.catno_key(q)
        catno_key = key.lower() if key and re.search(r"\d", key) else None
        with self.db.connect() as con:
            rows = con.execute(
                "SELECT id, artist, title, tracks, label, catno, notes, updated_at FROM items "
                "WHERE user_id=? AND deleted_at IS NULL",
                (user_id,),
            ).fetchall()
        hits: list[tuple[float, float, str]] = []
        for r in rows:
            fields = _search_fields(r)
            for f in SEARCH_FIELDS:
                if _matches(words, fields, [f], catno_key):
                    counts[f] += 1
            if _matches(words, fields, [field] if field else list(SEARCH_FIELDS), catno_key):
                hits.append((_score(words, fields), r["updated_at"], r["id"]))
        hits.sort(reverse=True)
        return self.list_items(user_id, ids=[h[2] for h in hits]), counts

    def update_item(self, item_id: str, touch: bool = True, **fields) -> dict | None:
        """touch=False leaves updated_at alone (background fills shouldn't reorder
        the 'recently changed' list)."""
        fields = {k: v for k, v in fields.items() if k in ITEM_FIELDS}
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            stamp = ", updated_at=?" if touch else ""
            args = (*fields.values(), *((time.time(),) if touch else ()), item_id)
            with self.db.connect() as con:
                con.execute(
                    f"UPDATE items SET {sets}{stamp} WHERE id=? AND deleted_at IS NULL", args
                )
        return self.get_item(item_id)

    def missing_release_details(self) -> list[tuple[str, int]]:
        """(item id, release id) for matched items saved before released/tracks were
        stored; the app fills them in from the Discogs DB."""
        with self.db.connect() as con:
            return [
                (r[0], r[1])
                for r in con.execute(
                    "SELECT id, release_id FROM items "
                    "WHERE release_id IS NOT NULL AND tracks IS NULL AND deleted_at IS NULL"
                )
            ]

    def missing_match_certainty(self) -> list[str]:
        """Matched items saved before match certainty was recorded."""
        with self.db.connect() as con:
            return [
                r[0]
                for r in con.execute(
                    "SELECT id FROM items "
                    "WHERE release_id IS NOT NULL AND match_basis IS NULL AND deleted_at IS NULL"
                )
            ]

    def missing_levels(self) -> list[str]:
        """Records saved before levels existed: a chosen release, or an identification
        result, and no level yet (level_note is '' once looked at, so each is done once)."""
        with self.db.connect() as con:
            return [
                r[0]
                for r in con.execute(
                    "SELECT id FROM items WHERE level IS NULL AND level_note IS NULL "
                    "AND (release_id IS NOT NULL OR identify_json IS NOT NULL) "
                    "AND deleted_at IS NULL"
                )
            ]

    def save_identify(self, item_id: str, result: dict, touch: bool = True) -> None:
        """touch=False: a background recompute (e.g. a changed preference), not a change
        to the record, so it doesn't reorder 'recently changed'."""
        stamp = ", updated_at=?" if touch else ""
        with self.db.connect() as con:
            con.execute(
                "UPDATE items SET identify_json=?, identify_state='done', identify_error=NULL"
                f"{stamp} WHERE id=? AND deleted_at IS NULL",
                (json.dumps(result), *((time.time(),) if touch else ()), item_id),
            )

    def pending_identify(self) -> list[str]:
        """Background runs that were queued or running when the server stopped."""
        with self.db.connect() as con:
            return [
                r[0]
                for r in con.execute(
                    "SELECT id FROM items WHERE identify_state IN ('queued', 'running') "
                    "AND deleted_at IS NULL ORDER BY updated_at"
                )
            ]

    def waiting_reads(self, before: float) -> list[tuple[str, str | None]]:
        """(item id, owner) of records created to be read with their batch at the end of
        the add flow that are still waiting since `before` (the phone never said the
        batch was done: app closed mid-batch)."""
        with self.db.connect() as con:
            return [
                (r[0], r[1])
                for r in con.execute(
                    "SELECT id, user_id FROM items WHERE identify_state = 'waiting' "
                    "AND deleted_at IS NULL AND created_at < ? ORDER BY created_at",
                    (before,),
                )
            ]

    # -- Claude call log ----------------------------------------------------
    def log_call(
        self,
        item_id: str,
        stage: str,
        model: str,
        usage: dict,
        cost: float | None,
        user_id: str | None = None,
    ):
        """user_id defaults to the item's owner (pass it for calls not about one item)."""
        with self.db.connect() as con:
            row = con.execute(
                "SELECT i.capture_mode, (SELECT count(*) FROM photos p "
                "WHERE p.item_id = i.id AND p.deleted_at IS NULL), i.user_id FROM items i WHERE i.id=?",
                (item_id,),
            ).fetchone()
            mode, photos, owner = row if row else (None, None, None)
            con.execute(
                "INSERT INTO api_calls(item_id, user_id, stage, model, input_tokens, output_tokens, "
                "cache_write_tokens, cache_read_tokens, cost_usd, capture_mode, photo_count, at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item_id,
                    user_id or owner,
                    stage,
                    model,
                    usage.get("input_tokens", 0),
                    usage.get("output_tokens", 0),
                    usage.get("cache_write_tokens", 0),
                    usage.get("cache_read_tokens", 0),
                    cost,
                    mode,
                    photos,
                    time.time(),
                ),
            )

    def api_calls(self, user_id: str | None = None) -> list[dict]:
        """One user's calls, or everyone's (None: the operator's view)."""
        with self.db.connect() as con:
            if user_id is None:
                rows = con.execute("SELECT * FROM api_calls ORDER BY at")
            else:
                rows = con.execute(
                    "SELECT * FROM api_calls WHERE user_id=? ORDER BY at", (user_id,)
                )
            return [dict(r) for r in rows]

    # -- settings -----------------------------------------------------------
    def settings(self, user_id: str) -> dict:
        with self.db.connect() as con:
            rows = {
                r["key"]: r["value"]
                for r in con.execute(
                    "SELECT key, value FROM user_settings WHERE user_id=?", (user_id,)
                )
            }
        return {**DEFAULT_SETTINGS, **{k: v for k, v in rows.items() if k in DEFAULT_SETTINGS}}

    def preferred_countries(self, user_id: str | None) -> list[str]:
        if not user_id:
            return []
        raw = self.settings(user_id)["countries"]
        return [c.strip() for c in raw.split(",") if c.strip()]

    def update_settings(self, user_id: str, **values: str) -> dict:
        with self.db.connect() as con:
            for k, v in values.items():
                if k in DEFAULT_SETTINGS:
                    con.execute(
                        "INSERT INTO user_settings(user_id, key, value) VALUES (?, ?, ?) "
                        "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value",
                        (user_id, k, v),
                    )
        return self.settings(user_id)

    def delete_item(self, item_id: str) -> bool:
        """Soft delete: the row stays as a tombstone (deleted_at + updated_at) so a
        future device<->cloud sync can tell "deleted here" from "never synced"
        (docs/ROADMAP.md). Its contents are cleared and the photo files go now:
        nothing needs them. Every read filters tombstones out."""
        now = time.time()
        # The tombstone keeps only what sync needs (id, owner, when): the record's
        # contents go, so "deleted" means deleted (privacy policy).
        cleared = ", ".join(f"{c}=NULL" for c in (*TOMBSTONE_CLEARS,))
        with self.db.connect() as con:
            n = con.execute(
                f"UPDATE items SET deleted_at=?, updated_at=?, {cleared} "
                "WHERE id=? AND deleted_at IS NULL",
                (now, now, item_id),
            ).rowcount
            con.execute(
                "UPDATE photos SET deleted_at=?, crop_json=NULL "
                "WHERE item_id=? AND deleted_at IS NULL",
                (now, item_id),
            )
        d = self.photo_dir / item_id
        if d.exists():
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
        return n > 0

    def reassign_user(self, from_id: str, to_id: str) -> int:
        """Move everything of one user's to another (the placeholder owner's records
        to the real owner, once DEADWAX_OWNER_EMAIL is set). Settings the target
        already has win. Returns how many records moved."""
        with self.db.connect() as con:
            n = con.execute("UPDATE items SET user_id=? WHERE user_id=?", (to_id, from_id)).rowcount
            con.execute("UPDATE api_calls SET user_id=? WHERE user_id=?", (to_id, from_id))
            con.execute(
                "INSERT INTO user_settings(user_id, key, value) "
                "SELECT ?, key, value FROM user_settings WHERE user_id=? ON CONFLICT DO NOTHING",
                (to_id, from_id),
            )
            con.execute("DELETE FROM user_settings WHERE user_id=?", (from_id,))
        groups = self.photo_dir / "_groups"
        for meta_path in groups.glob("*.json") if groups.is_dir() else []:
            try:
                meta = json.loads(meta_path.read_text())
            except (OSError, ValueError):
                continue
            if meta.get("user_id") == from_id:
                meta_path.write_text(json.dumps({**meta, "user_id": to_id}))
        return n

    def delete_user_data(self, user_id: str, unowned_groups: bool = False) -> int:
        """Everything of one user's: records, photo rows and files (group photos too),
        settings. A hard delete, not tombstones: there's no account left to sync.
        The Claude call log is kept for costs, detached from the person
        (user_id 'deleted'). unowned_groups: also group photos from before accounts
        (they're the owner's). Returns how many records were removed."""
        with self.db.connect() as con:
            ids = [r[0] for r in con.execute("SELECT id FROM items WHERE user_id=?", (user_id,))]
            for item_id in ids:
                con.execute("DELETE FROM photos WHERE item_id=?", (item_id,))
            con.execute("DELETE FROM items WHERE user_id=?", (user_id,))
            con.execute("DELETE FROM user_settings WHERE user_id=?", (user_id,))
            con.execute("UPDATE api_calls SET user_id='deleted' WHERE user_id=?", (user_id,))
        for item_id in ids:
            shutil.rmtree(self.photo_dir / item_id, ignore_errors=True)
        groups = self.photo_dir / "_groups"
        for meta in groups.glob("*.json") if groups.is_dir() else []:
            try:
                owner = json.loads(meta.read_text()).get("user_id")
            except (OSError, ValueError):
                continue
            if owner == user_id or (owner is None and unowned_groups):
                gid = meta.stem
                for f in (meta, groups / f"{gid}.jpg", groups / f"{gid}_thumb.jpg"):
                    f.unlink(missing_ok=True)
        return len(ids)

    # -- photos -------------------------------------------------------------
    def _photo(self, row) -> dict:
        """API shape. `url` is always the original; `display` is the crop when there
        is one. Crop and thumb URLs carry a version so a re-crop isn't hidden by
        the browser cache."""
        p = {k: v for k, v in dict(row).items() if k not in ("deleted_at", "crop_json")}
        saved = json.loads(row["crop_json"]) if row["crop_json"] else None
        # {"source": "user"} alone = you chose the whole photo (no crop file)
        crop = saved if saved and "x0" in saved else None
        base = f"/photos/{p['item_id']}/{p['id']}"
        v = f"?v={zlib.crc32(row['crop_json'].encode()):08x}" if crop else ""
        crop_url = f"{base}_crop.jpg{v}" if crop else None
        return {
            **p,
            "crop": crop,
            # your own crop (or "no crop"): suggestions never replace it
            "crop_locked": bool(saved and saved.get("source") == "user"),
            "url": f"{base}.jpg",
            "crop_url": crop_url,
            "display": crop_url or f"{base}.jpg",
            "thumb": f"{base}_thumb.jpg{v}",
            # dead wax: the ring straightened (made on first request)
            "strip": f"/api/photos/{p['id']}/strip" if p["role"].startswith("runout") else None,
        }

    def photo_paths(self, item_id: str, photo_id: str) -> tuple[Path, Path]:
        d = self.photo_dir / item_id
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{photo_id}.jpg", d / f"{photo_id}_thumb.jpg"

    def crop_path(self, item_id: str, photo_id: str) -> Path:
        return self.photo_dir / item_id / f"{photo_id}_crop.jpg"

    def get_photo(self, photo_id: str) -> dict | None:
        with self.db.connect() as con:
            row = con.execute(
                "SELECT * FROM photos WHERE id=? AND deleted_at IS NULL", (photo_id,)
            ).fetchone()
        return self._photo(row) if row else None

    def owner_of(self, item_id: str) -> str | None:
        """The user an item belongs to (deleted items too: their files are gone anyway)."""
        with self.db.connect() as con:
            row = con.execute("SELECT user_id FROM items WHERE id=?", (item_id,)).fetchone()
        return row[0] if row else None

    def set_crop(self, photo_id: str, crop: dict | None) -> dict | None:
        """Record a crop (the files are written by the caller, see images.save_crop)."""
        with self.db.connect() as con:
            con.execute(
                "UPDATE photos SET crop_json=? WHERE id=? AND deleted_at IS NULL",
                (json.dumps(crop, sort_keys=True) if crop else None, photo_id),
            )
            con.execute(
                "UPDATE items SET updated_at=? WHERE id=(SELECT item_id FROM photos WHERE id=?)",
                (time.time(), photo_id),
            )
        return self.get_photo(photo_id)

    def set_role(self, photo_id: str, role: str) -> dict | None:
        """Re-tag a photo (e.g. a runout taken for the wrong side). A single-photo role
        that's already taken moves the old holder to 'other' rather than losing it."""
        with self.db.connect() as con:
            row = con.execute(
                "SELECT item_id FROM photos WHERE id=? AND deleted_at IS NULL", (photo_id,)
            ).fetchone()
            if row is None:
                return None
            if role not in MULTI_ROLES:
                con.execute(
                    "UPDATE photos SET role='other' WHERE item_id=? AND role=? AND id!=? "
                    "AND deleted_at IS NULL",
                    (row["item_id"], role, photo_id),
                )
            con.execute("UPDATE photos SET role=? WHERE id=?", (role, photo_id))
            con.execute("UPDATE items SET updated_at=? WHERE id=?", (time.time(), row["item_id"]))
        return self.get_photo(photo_id)

    def add_photo(self, item_id: str, role: str, width: int, height: int, photo_id: str) -> dict:
        with self.db.connect() as con:
            con.execute(
                "INSERT INTO photos(id, item_id, role, width, height, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (photo_id, item_id, role, width, height, time.time()),
            )
            con.execute("UPDATE items SET updated_at=? WHERE id=?", (time.time(), item_id))
            row = con.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
        return self._photo(row)

    def delete_photo(self, photo_id: str) -> bool:
        """Soft delete, like delete_item; the files go now."""
        now = time.time()
        with self.db.connect() as con:
            row = con.execute(
                "SELECT item_id FROM photos WHERE id=? AND deleted_at IS NULL", (photo_id,)
            ).fetchone()
            if row is None:
                return False
            con.execute("UPDATE photos SET deleted_at=? WHERE id=?", (now, photo_id))
            con.execute("UPDATE items SET updated_at=? WHERE id=?", (now, row["item_id"]))
        for p in (
            *self.photo_paths(row["item_id"], photo_id),
            self.crop_path(row["item_id"], photo_id),
        ):
            p.unlink(missing_ok=True)
        return True


def _identify_summary(identify_json: str | None) -> dict | None:
    """Enough of the last identification for a list row (batch scan results,
    collection badges) without shipping the whole result."""
    if not identify_json:
        return None
    r = json.loads(identify_json)
    verdict = (r.get("assessment") or {}).get("verdict", "none")
    cands = {c["id"]: c for c in r.get("candidates") or []}
    narrow = r.get("narrow") or {}
    best_id = narrow.get("choice") or (r.get("assessment") or {}).get("release_id")
    if best_id is None and r.get("candidates"):
        best_id = r["candidates"][0]["id"]
    best = cands.get(best_id) if best_id is not None else None
    return {
        "verdict": verdict,
        "best": {k: best.get(k) for k in ("id", "artist", "title", "year", "catno", "country")}
        if best
        else None,
        "decided_by": "questions" if narrow.get("choice") else "match" if best else None,
        "question": bool(narrow.get("question")),
        # what reading the covers found: 'found' / 'needs_label' (ask for a label photo)
        "covers": r.get("covers"),
    }


# -- search ------------------------------------------------------------------
# How much a word matching in each field counts towards ranking.
_WEIGHTS = {"artist": 3.0, "album": 3.0, "catno": 2.0, "label": 2.0, "song": 1.0, "notes": 1.0}


def _fold(text: str) -> str:
    """Lower case, accents removed: 'Björk' and 'bjork' match."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _tokens(text: str | None) -> list[str]:
    return re.findall(r"[^\W_]+", _fold(text)) if text else []


def _search_fields(r) -> dict[str, list[str]]:
    """An item's searchable words per field. The catalog number counts both as
    printed and as its normalized key."""
    return {
        "artist": _tokens(r["artist"]),
        "album": _tokens(r["title"]),
        "song": _tokens(r["tracks"]),
        "label": _tokens(r["label"]),
        "catno": _tokens(r["catno"]) + _tokens(N.catno_key(r["catno"])),
        "notes": _tokens(r["notes"]),
    }


def _matches(
    words: list[str], fields: dict[str, list[str]], where: list[str], catno_key: str | None
) -> bool:
    if catno_key and "catno" in where and any(t.startswith(catno_key) for t in fields["catno"]):
        return True
    pool = [t for f in where for t in fields[f]]
    return all(any(t.startswith(w) for t in pool) for w in words)


def _score(words: list[str], fields: dict[str, list[str]]) -> float:
    """Best field per word; a whole-word match beats a prefix."""
    total = 0.0
    for w in words:
        best = 0.0
        for f, toks in fields.items():
            if any(t == w for t in toks):
                best = max(best, _WEIGHTS[f] * 1.5)
            elif any(t.startswith(w) for t in toks):
                best = max(best, _WEIGHTS[f])
        total += best
    return total
