"""Your collection: items (records you've scanned) and their photos.

Kept in its own SQLite file so rebuilding the Discogs DB never touches it.
An item starts as a 'draft' while you take photos, and becomes 'confirmed'
once it's matched to a Discogs release (or 'unmatched' if you give up for now).

Full-text search runs over an FTS5 index kept in the same file (items_fts). It's
derived data: rebuilt on every start and refreshed whenever an item changes.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from pathlib import Path

from vinyl.discogs import normalize as N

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
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    role        TEXT NOT NULL,   -- front | back | label_a | label_b | ... | runout | other
    width       INTEGER,
    height      INTEGER,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_photos_item ON photos(item_id);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    item_id UNINDEXED, artist, album, song, label, catno, notes,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""
# Columns added after the first release of the schema; older DBs get them on open.
LATER_COLUMNS = {
    "identify_json": "TEXT",
    "released": "TEXT",
    "tracks": "TEXT",
    "rating": "INTEGER",
    "match_confidence": "TEXT",
    "match_basis": "TEXT",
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
)
# Internal columns the API never returns.
_PRIVATE = ("identify_json", "tracks")
ROLES = (
    "front",
    "back",
    "label_a",
    "label_b",
    "label_c",
    "label_d",
    "label_e",
    "label_f",
    "gatefold",
    "runout",
    "other",
)


class Store:
    def __init__(self, db_path: Path, photo_dir: Path):
        self.db_path = db_path
        self.photo_dir = photo_dir
        db_path.parent.mkdir(parents=True, exist_ok=True)
        photo_dir.mkdir(parents=True, exist_ok=True)
        with self._con() as con:
            con.executescript(SCHEMA)
            cols = {r[1] for r in con.execute("PRAGMA table_info(items)")}
            for col, kind in LATER_COLUMNS.items():
                if col not in cols:
                    con.execute(f"ALTER TABLE items ADD COLUMN {col} {kind}")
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
            con.execute("DELETE FROM items_fts")
            for (item_id,) in con.execute("SELECT id FROM items").fetchall():
                _index(con, item_id)

    def _con(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        return con

    # -- items --------------------------------------------------------------
    def create_item(self) -> dict:
        now = time.time()
        item_id = uuid.uuid4().hex[:12]
        with self._con() as con:
            con.execute(
                "INSERT INTO items(id, created_at, updated_at) VALUES (?, ?, ?)",
                (item_id, now, now),
            )
            _index(con, item_id)
        item = self.get_item(item_id)
        assert item is not None  # just inserted
        return item

    def get_item(self, item_id: str) -> dict | None:
        with self._con() as con:
            row = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None:
                return None
            photos = con.execute(
                "SELECT * FROM photos WHERE item_id=? ORDER BY created_at", (item_id,)
            ).fetchall()
        d = dict(row)
        d["identify"] = json.loads(d.pop("identify_json") or "null")
        d.pop("tracks")
        return {**d, "photos": [self._photo(p) for p in photos]}

    def list_items(self, status: str | None = None, ids: list[str] | None = None) -> list[dict]:
        """Summaries, newest change first; with `ids`, just those, in that order."""
        sql = """SELECT i.*, (SELECT p.id FROM photos p WHERE p.item_id = i.id
                              ORDER BY p.role != 'front', p.created_at LIMIT 1) AS cover_id,
                            (SELECT count(*) FROM photos p WHERE p.item_id = i.id) AS photo_count
                 FROM items i"""
        where, args = [], []
        if status:
            where.append("i.status = ?")
            args.append(status)
        if ids is not None:
            if not ids:
                return []
            where.append(f"i.id IN ({','.join('?' * len(ids))})")
            args += ids
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY i.updated_at DESC"
        with self._con() as con:
            rows = con.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = {k: v for k, v in dict(r).items() if k not in _PRIVATE}
            cover = d.pop("cover_id")
            d["cover_thumb"] = f"/photos/{d['id']}/{cover}_thumb.jpg" if cover else None
            out.append(d)
        if ids is not None:
            order = {item_id: n for n, item_id in enumerate(ids)}
            out.sort(key=lambda d: order[d["id"]])
        return out

    def search(self, q: str, field: str | None = None) -> tuple[list[dict], dict[str, int]]:
        """Full-text search of the collection: matching item summaries (best match
        first, restricted to `field` if given) and how many items match in each
        field, so the UI can ask which one the user meant."""
        counts = {f: 0 for f in SEARCH_FIELDS}
        if _match_expr(q, None) is None:
            return [], counts
        with self._con() as con:
            for f in SEARCH_FIELDS:
                counts[f] = con.execute(
                    "SELECT count(*) FROM items_fts WHERE items_fts MATCH ?", (_match_expr(q, f),)
                ).fetchone()[0]
            ids = [
                r[0]
                for r in con.execute(
                    "SELECT item_id FROM items_fts WHERE items_fts MATCH ? ORDER BY rank",
                    (_match_expr(q, field),),
                )
            ]
        return self.list_items(ids=ids), counts

    def update_item(self, item_id: str, touch: bool = True, **fields) -> dict | None:
        """touch=False leaves updated_at alone (background fills shouldn't reorder
        the 'recently changed' list)."""
        fields = {k: v for k, v in fields.items() if k in ITEM_FIELDS}
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            stamp = ", updated_at=?" if touch else ""
            args = (*fields.values(), *((time.time(),) if touch else ()), item_id)
            with self._con() as con:
                con.execute(f"UPDATE items SET {sets}{stamp} WHERE id=?", args)
                _index(con, item_id)
        return self.get_item(item_id)

    def missing_release_details(self) -> list[tuple[str, int]]:
        """(item id, release id) for matched items saved before released/tracks were
        stored; the app fills them in from the Discogs DB."""
        with self._con() as con:
            return [
                (r[0], r[1])
                for r in con.execute(
                    "SELECT id, release_id FROM items WHERE release_id IS NOT NULL AND tracks IS NULL"
                )
            ]

    def missing_match_certainty(self) -> list[str]:
        """Matched items saved before match certainty was recorded."""
        with self._con() as con:
            return [
                r[0]
                for r in con.execute(
                    "SELECT id FROM items WHERE release_id IS NOT NULL AND match_basis IS NULL"
                )
            ]

    def save_identify(self, item_id: str, result: dict) -> None:
        with self._con() as con:
            con.execute(
                "UPDATE items SET identify_json=?, updated_at=? WHERE id=?",
                (json.dumps(result), time.time(), item_id),
            )

    def delete_item(self, item_id: str) -> bool:
        with self._con() as con:
            n = con.execute("DELETE FROM items WHERE id=?", (item_id,)).rowcount
            con.execute("DELETE FROM items_fts WHERE item_id=?", (item_id,))
        d = self.photo_dir / item_id
        if d.exists():
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
        return n > 0

    # -- photos -------------------------------------------------------------
    def _photo(self, row) -> dict:
        p = dict(row)
        base = f"/photos/{p['item_id']}/{p['id']}"
        return {**p, "url": f"{base}.jpg", "thumb": f"{base}_thumb.jpg"}

    def photo_paths(self, item_id: str, photo_id: str) -> tuple[Path, Path]:
        d = self.photo_dir / item_id
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{photo_id}.jpg", d / f"{photo_id}_thumb.jpg"

    def add_photo(self, item_id: str, role: str, width: int, height: int, photo_id: str) -> dict:
        with self._con() as con:
            con.execute(
                "INSERT INTO photos(id, item_id, role, width, height, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (photo_id, item_id, role, width, height, time.time()),
            )
            con.execute("UPDATE items SET updated_at=? WHERE id=?", (time.time(), item_id))
            row = con.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
        return self._photo(row)

    def delete_photo(self, photo_id: str) -> bool:
        with self._con() as con:
            row = con.execute("SELECT item_id FROM photos WHERE id=?", (photo_id,)).fetchone()
            if row is None:
                return False
            con.execute("DELETE FROM photos WHERE id=?", (photo_id,))
        for p in self.photo_paths(row["item_id"], photo_id):
            p.unlink(missing_ok=True)
        return True


# -- search index ------------------------------------------------------------
def _index(con: sqlite3.Connection, item_id: str) -> None:
    """(Re)write one item's row in items_fts. The catalog number is indexed both
    as printed and as its normalized key, so 'sk-032', 'SK 032' and 'sk032' all hit."""
    con.execute("DELETE FROM items_fts WHERE item_id=?", (item_id,))
    r = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if r is None:
        return
    catno = " ".join(filter(None, (r["catno"], N.catno_key(r["catno"]))))
    con.execute(
        "INSERT INTO items_fts(item_id, artist, album, song, label, catno, notes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (item_id, r["artist"], r["title"], r["tracks"], r["label"], catno, r["notes"]),
    )


def _match_expr(q: str, field: str | None) -> str | None:
    """User text -> safe FTS5 query: every word quoted and prefix-matched (so it
    works while typing), all required, optionally limited to one column. A
    catalog-number-shaped query also matches the normalized catno key."""
    words = re.findall(r"\w+", q, flags=re.UNICODE)[:12]
    if not words:
        return None
    expr = " AND ".join(f'"{w}"*' for w in words)
    key = N.catno_key(q)
    catno_alt = f' OR {{catno}} : "{key}"*' if key and re.search(r"\d", key) else ""
    if field is None:
        return f"({expr}){catno_alt}"
    if field == "catno":
        return f"{{catno}} : ({expr}){catno_alt}"
    return f"{{{field}}} : ({expr})"
