"""Your collection: items (records you've scanned) and their photos.

Kept in its own SQLite file so rebuilding the Discogs DB never touches it.
An item starts as a 'draft' while you take photos, and becomes 'confirmed'
once it's matched to a Discogs release (or 'unmatched' if you give up for now).
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path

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
"""

ITEM_FIELDS = ("status", "release_id", "master_id", "artist", "title", "year", "label",
               "catno", "notes")
ROLES = ("front", "back", "label_a", "label_b", "label_c", "label_d", "label_e",
         "label_f", "gatefold", "runout", "other")


class Store:
    def __init__(self, db_path: Path, photo_dir: Path):
        self.db_path = db_path
        self.photo_dir = photo_dir
        db_path.parent.mkdir(parents=True, exist_ok=True)
        photo_dir.mkdir(parents=True, exist_ok=True)
        with self._con() as con:
            con.executescript(SCHEMA)
            cols = {r[1] for r in con.execute("PRAGMA table_info(items)")}
            if "identify_json" not in cols:  # databases created before identification
                con.execute("ALTER TABLE items ADD COLUMN identify_json TEXT")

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
            con.execute("INSERT INTO items(id, created_at, updated_at) VALUES (?, ?, ?)",
                        (item_id, now, now))
        return self.get_item(item_id)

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
        return {**d, "photos": [self._photo(p) for p in photos]}

    def list_items(self, status: str | None = None) -> list[dict]:
        sql = """SELECT i.*, (SELECT p.id FROM photos p WHERE p.item_id = i.id
                              ORDER BY p.role != 'front', p.created_at LIMIT 1) AS cover_id,
                            (SELECT count(*) FROM photos p WHERE p.item_id = i.id) AS photo_count
                 FROM items i"""
        args: tuple = ()
        if status:
            sql += " WHERE i.status = ?"
            args = (status,)
        sql += " ORDER BY i.updated_at DESC"
        with self._con() as con:
            rows = con.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d.pop("identify_json", None)
            cover = d.pop("cover_id")
            d["cover_thumb"] = f"/photos/{d['id']}/{cover}_thumb.jpg" if cover else None
            out.append(d)
        return out

    def update_item(self, item_id: str, **fields) -> dict | None:
        fields = {k: v for k, v in fields.items() if k in ITEM_FIELDS}
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            with self._con() as con:
                con.execute(f"UPDATE items SET {sets}, updated_at=? WHERE id=?",
                            (*fields.values(), time.time(), item_id))
        return self.get_item(item_id)

    def save_identify(self, item_id: str, result: dict) -> None:
        with self._con() as con:
            con.execute("UPDATE items SET identify_json=?, updated_at=? WHERE id=?",
                        (json.dumps(result), time.time(), item_id))

    def delete_item(self, item_id: str) -> bool:
        with self._con() as con:
            n = con.execute("DELETE FROM items WHERE id=?", (item_id,)).rowcount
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

    def add_photo(self, item_id: str, role: str, width: int, height: int,
                  photo_id: str) -> dict:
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
