"""Build a SQLite database from a month of Discogs dump files.

Parsing runs in a process pool (lxml + row building is the bottleneck); the main
process is the single SQLite writer. The database is built under a temporary
name with durability turned off, indexed, then atomically renamed into place.
"""

from __future__ import annotations

import os
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from tqdm import tqdm

from . import musicbrainz, schema, signatures
from .parse import PARSERS, iter_chunks, open_dump, parse_chunk

# Load order doesn't matter for correctness (no FK enforcement); small first so
# problems surface quickly.
KINDS = ("labels", "artists", "masters", "releases")


def _connect_for_bulk(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute("PRAGMA cache_size=-1048576")  # 1 GiB page cache
    con.execute("PRAGMA locking_mode=EXCLUSIVE")
    return con


def _bounded_imap(pool: ProcessPoolExecutor, fn, items, max_pending: int):
    """Ordered map over a lazy iterable without reading it all into memory."""
    pending = []
    for item in items:
        pending.append(pool.submit(fn, item))
        if len(pending) >= max_pending:
            yield pending.pop(0).result()
    for fut in pending:
        yield fut.result()


def load_kind(
    con: sqlite3.Connection, kind: str, path: Path, *, workers: int, limit: int | None = None
) -> int:
    tag, _ = PARSERS[kind]
    sql = {t: schema.insert_sql(t) for t in schema.COLUMNS}
    total = 0
    size = path.stat().st_size
    with (
        open_dump(path) as stream,
        ProcessPoolExecutor(max_workers=workers) as pool,
        tqdm(total=size, unit="B", unit_scale=True, desc=kind) as bar,
    ):
        chunks = iter_chunks(stream, tag)
        last_pos = 0
        for n, rows in _bounded_imap(
            pool, partial(parse_chunk, kind), chunks, max_pending=workers * 3
        ):
            con.execute("BEGIN")
            for table, rs in rows.items():
                con.executemany(sql[table], rs)
            con.execute("COMMIT")
            total += n
            # progress by compressed bytes consumed
            pos = _compressed_pos(stream)
            bar.update(pos - last_pos)
            bar.set_postfix(records=f"{total:,}")
            last_pos = pos
            if limit and total >= limit:
                break
    return total


def _compressed_pos(stream) -> int:
    fileobj = getattr(stream, "fileobj", None)  # gzip.GzipFile
    try:
        return (fileobj or stream).tell()
    except (OSError, ValueError):
        return 0


def build(
    dump_dir: Path,
    date: str,
    out_path: Path,
    *,
    workers: int | None = None,
    limit: int | None = None,
    kinds: tuple[str, ...] = KINDS,
    fts: bool = True,
) -> Path:
    """Build `out_path` from dump_dir/discogs_{date}_{kind}.xml.gz files."""
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".building")
    tmp.unlink(missing_ok=True)

    con = _connect_for_bulk(tmp)
    con.executescript(schema.TABLES)
    counts: dict[str, int] = {}
    started = time.time()
    for kind in kinds:
        path = dump_dir / f"discogs_{date}_{kind}.xml.gz"
        if not path.exists():
            raise FileNotFoundError(path)
        counts[kind] = load_kind(con, kind, path, workers=workers, limit=limit)

    print("Creating indexes…", flush=True)
    t = time.time()
    con.executescript(schema.INDEXES)
    print(f"  done in {time.time() - t:,.0f}s")
    if fts:
        print("Building full-text index…", flush=True)
        t = time.time()
        con.executescript(schema.FTS)
        print(f"  done in {time.time() - t:,.0f}s")
    if "releases" in kinds:
        print("Learning runout signatures…", flush=True)
        signatures.build(con)
    if "artists" in kinds:
        # The newest MusicBrainz dump already downloaded (`make musicbrainz` fetches one);
        # without it, sort names come from the Discogs rules alone.
        dumps = sorted(musicbrainz.DUMPS.glob("artist_*.tar.xz"))
        print(f"Artist sort names ({dumps[-1].name if dumps else 'no MusicBrainz dump'})…")
        links = musicbrainz.read_dump(dumps[-1]) if dumps else iter(())
        musicbrainz.build(con, links, dump=musicbrainz.dump_date(dumps[-1]) if dumps else "")

    meta = {
        "dump_date": date,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "build_seconds": str(int(time.time() - started)),
        "schema_version": "1",
        **{f"count_{k}": str(v) for k, v in counts.items()},
    }
    con.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", meta.items())
    con.execute("ANALYZE")
    con.close()

    # Re-open in normal mode so the file is left in WAL for concurrent readers.
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=WAL")
    con.close()
    os.replace(tmp, out_path)
    return out_path
