"""A serving copy of the Discogs DB: just what the app reads.

The full build keeps everything in the dump (the data has uses beyond matching), and
that's ~50 GB. The app only reads vinyl releases and a handful of their tables, so the
copy deployed with it keeps:

- releases where is_vinyl = 1 (all columns, notes included);
- their labels/catalog numbers, identifiers (barcodes, runouts), tracks, formats,
  companies, genres and styles;
- the full-text index, rebuilt over those releases.

- of the credits (release_extraartists), only lacquer cutting / mastering ones: they
  say who cut a pressing, which runout signatures identify (signatures.py);
- the runout signature tables (copied when the source has them, else learned here);
- release_artists and the artist sort names (`artist_sort`, musicbrainz.py) of those
  artists, for sorting the collection by artist;
- the masters those releases belong to (original year, main release), for records
  known as an album or edition (api/record_level.py).

Left out: other credits, release_track_artists, series, videos, mb_artists, and the
artist / label tables and master child tables. When a feature needs one of them, add it to KEEP
(and its indexes come along) — the full DB still has it.

    deadwax-data thin                     # current.sqlite -> serving_YYYYMMDD.sqlite
    make thin
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

from . import schema, signatures

# Child tables (keyed by release_id) the app reads: discogs_db.py, identify/match.py,
# identify/pressings.py, identify/service.py.
KEEP = (
    "release_labels",
    "release_identifiers",
    "release_tracks",
    "release_formats",
    "release_companies",
    "release_genres",
    "release_styles",
    "release_artists",
)


def _indexes_for(tables: set[str]) -> list[str]:
    """The full build's CREATE INDEX statements for these tables."""
    out = []
    for stmt in schema.INDEXES.split(";"):
        stmt = stmt.strip()
        if stmt.startswith("CREATE INDEX"):
            table = stmt.split(" ON ", 1)[1].split("(", 1)[0].strip()
            if table in tables:
                out.append(stmt)
    return out


def thin(src: Path, out: Path, log=print) -> dict[str, int]:
    """Write the serving copy of `src` to `out` (atomically). Returns rows per table."""
    tmp = out.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp, uri=True)  # so the source can be attached read-only
    con.executescript(
        "PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=MEMORY;"
        "PRAGMA cache_size=-1000000;"  # ~1 GB page cache for the build
    )
    con.execute("ATTACH DATABASE ? AS src", (f"file:{src}?mode=ro",))
    ddl = dict(con.execute("SELECT name, sql FROM src.sqlite_master WHERE type='table'").fetchall())
    counts: dict[str, int] = {}

    started = time.time()
    con.execute(ddl["meta"])
    con.execute("INSERT INTO meta SELECT * FROM src.meta")
    con.execute(ddl["releases"])
    counts["releases"] = con.execute(
        "INSERT INTO releases SELECT * FROM src.releases WHERE is_vinyl = 1"
    ).rowcount
    con.commit()
    log(f"  releases          {counts['releases']:>12,}  ({time.time() - started:.0f}s)")
    for table in KEEP:
        t = time.time()
        con.execute(ddl[table])
        counts[table] = con.execute(
            f"INSERT INTO {table} SELECT c.* FROM src.{table} c "
            "JOIN releases r ON r.id = c.release_id"
        ).rowcount
        con.commit()
        log(f"  {table:<17} {counts[table]:>12,}  ({time.time() - t:.0f}s)")
    t = time.time()
    con.execute(ddl["masters"])
    counts["masters"] = con.execute(
        "INSERT INTO masters SELECT m.* FROM src.masters m "
        "WHERE m.id IN (SELECT master_id FROM releases WHERE master_id > 0)"
    ).rowcount
    con.commit()
    log(f"  masters           {counts['masters']:>12,}  ({time.time() - t:.0f}s)")
    t = time.time()
    con.execute(ddl["release_extraartists"])
    counts["release_extraartists"] = con.execute(
        "INSERT INTO release_extraartists SELECT c.* FROM src.release_extraartists c "
        f"JOIN releases r ON r.id = c.release_id WHERE {signatures.engineer_role_sql('c.role')}"
    ).rowcount
    con.commit()
    log(
        f"  release_extraartists (cutting/mastering) {counts['release_extraartists']:>12,}  "
        f"({time.time() - t:.0f}s)"
    )

    t = time.time()
    for stmt in _indexes_for({"releases", "release_extraartists", *KEEP}):
        con.execute(stmt)
    con.commit()
    log(f"  indexes                         ({time.time() - t:.0f}s)")
    t = time.time()
    con.executescript(schema.FTS)
    log(f"  full-text index                 ({time.time() - t:.0f}s)")
    if all(t in ddl for t in signatures.TABLES):
        con.executescript(signatures.DDL)
        for table in signatures.TABLES:
            counts[table] = con.execute(f"INSERT INTO {table} SELECT * FROM src.{table}").rowcount
        con.commit()
        log(f"  runout signatures copied       ({counts['runout_marks']:,} marks)")
    else:
        log("  runout signatures (source has none; learning them)")
        counts.update(signatures.build(con, log=log))
    sorts: tuple[str, ...] = ()
    if "artist_sort" in ddl:
        con.execute(ddl["artist_sort"])
        counts["artist_sort"] = con.execute(
            "INSERT INTO artist_sort SELECT s.* FROM src.artist_sort s "
            "WHERE s.artist_id IN (SELECT artist_id FROM release_artists)"
        ).rowcount
        con.commit()
        sorts = ("artist_sort",)
        log(f"  artist_sort       {counts['artist_sort']:>12,}")
    else:
        log("  artist sort names: source has none (`make musicbrainz`)")
    con.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('serving_copy_of', ?), "
        "('serving_tables', ?)",
        (
            src.resolve().name,
            ",".join(
                ("releases", "masters", "release_extraartists", *KEEP, *signatures.TABLES, *sorts)
            ),
        ),
    )
    con.commit()
    con.execute("DETACH DATABASE src")
    con.execute("PRAGMA optimize")
    con.close()
    os.replace(tmp, out)
    return counts
