"""Read-only queries against the built Discogs SQLite DB.

This is the manual-search path for now; the photo matcher will add barcode /
catno / runout lookups here.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from vinyl.discogs import normalize as N


class NotBuilt(RuntimeError):
    pass


class DiscogsDB:
    def __init__(self, path: Path):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        if not self.path.exists():
            raise NotBuilt(f"Discogs database not built yet ({self.path})")
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con

    def available(self) -> bool:
        return self.path.exists()

    def search(self, q: str, *, vinyl_only: bool = True, limit: int = 30) -> list[dict]:
        """Free-text search; a query that looks like a barcode also checks barcodes,
        and every query also tries a normalized catalog-number match."""
        q = q.strip()
        if not q:
            return []
        with self.connect() as con:
            ids: list[int] = []

            bc = N.barcode_key(q)
            if bc and re.fullmatch(r"[\d\s-]+", q):
                ids += [
                    r[0]
                    for r in con.execute(
                        "SELECT DISTINCT release_id FROM release_identifiers "
                        "WHERE value_key=? AND type='Barcode' LIMIT ?",
                        (bc, limit),
                    )
                ]

            ck = N.catno_key(q)
            if ck:
                ids += [
                    r[0]
                    for r in con.execute(
                        "SELECT DISTINCT release_id FROM release_labels WHERE catno_key=? LIMIT ?",
                        (ck, limit),
                    )
                ]

            fts = _fts_query(q)
            if fts:
                vinyl_join = (
                    "JOIN releases r ON r.id = f.rowid AND r.is_vinyl = 1" if vinyl_only else ""
                )
                ids += [
                    r[0]
                    for r in con.execute(
                        f"SELECT f.rowid FROM release_fts f {vinyl_join} "
                        f"WHERE release_fts MATCH ? ORDER BY rank LIMIT ?",
                        (fts, limit * 2),
                    )
                ]

            seen: dict[int, None] = {}
            for i in ids:
                seen.setdefault(i, None)
            return self._summaries(con, list(seen)[:limit], vinyl_only)

    def _summaries(self, con, ids: list[int], vinyl_only: bool) -> list[dict]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = con.execute(
            f"""SELECT r.id, r.title, r.artists_display AS artist, r.year, r.country,
                       r.format_summary, r.master_id, r.is_vinyl,
                       (SELECT name  FROM release_labels WHERE release_id=r.id ORDER BY position LIMIT 1) AS label,
                       (SELECT catno FROM release_labels WHERE release_id=r.id ORDER BY position LIMIT 1) AS catno
                FROM releases r WHERE r.id IN ({marks})""",
            ids,
        ).fetchall()
        by_id = {r["id"]: dict(r) for r in rows}
        out = [by_id[i] for i in ids if i in by_id]
        return [r for r in out if r["is_vinyl"]] if vinyl_only else out

    def release(self, release_id: int) -> dict | None:
        with self.connect() as con:
            r = con.execute("SELECT * FROM releases WHERE id=?", (release_id,)).fetchone()
            if r is None:
                return None
            q = lambda sql: [dict(x) for x in con.execute(sql, (release_id,))]  # noqa: E731
            return {
                **dict(r),
                # 'released' as entered ('1969-09-00'); release_date is its valid ISO part
                "release_date": N.release_date(r["released"], r["year"]),
                "labels": q(
                    "SELECT label_id, name, catno FROM release_labels WHERE release_id=? ORDER BY position"
                ),
                "formats": q(
                    "SELECT name, qty, text, descriptions FROM release_formats WHERE release_id=? ORDER BY position"
                ),
                "tracks": q(
                    "SELECT position, title, duration, parent_idx FROM release_tracks WHERE release_id=? ORDER BY idx"
                ),
                "identifiers": q(
                    "SELECT type, description, value FROM release_identifiers WHERE release_id=? ORDER BY rowid"
                ),
                "companies": q(
                    "SELECT name, entity_type_name AS role FROM release_companies WHERE release_id=?"
                ),
                "genres": [
                    x["genre"] for x in q("SELECT genre FROM release_genres WHERE release_id=?")
                ],
                "styles": [
                    x["style"] for x in q("SELECT style FROM release_styles WHERE release_id=?")
                ],
            }


def _fts_query(q: str) -> str | None:
    """User text -> safe FTS5 query: each word quoted, prefix-matched, AND-ed."""
    words = re.findall(r"\w+", q, flags=re.UNICODE)
    if not words:
        return None
    return " ".join(f'"{w}"*' for w in words[:12])
