"""Copy a SQLite collection into Postgres (Phase 1, step 2).

    uv run python -m deadwax.api.migrate --to postgresql://... [--from data/collection.sqlite]
    make pg-migrate

Copies users, sessions, records, photo rows, the Claude call log and settings, in one
transaction. Pending sign-in emails aren't copied (they expire in minutes anyway).
Photo *files* stay where they are: both databases point at the same data/photos.

Refuses to copy into a database that already has records, so running it twice can't
duplicate or mix collections. The SQLite file is only read, never changed (beyond
bringing its schema up to date, which the app does on start anyway).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from .accounts import Accounts
from .db import Database
from .store import Store

# In dependency order (photos after items).
TABLES = ("users", "sessions", "items", "photos", "api_calls", "user_settings", "settings")


def migrate(source: Database, target: Database, photo_dir: Path) -> dict[str, int]:
    """Copy every TABLES row from source to target; returns rows copied per table."""
    for db in (source, target):  # create / upgrade both schemas
        Store(db, photo_dir)
        Accounts(db)
    copied: dict[str, int] = {}
    with source.connect() as src, target.connect() as dst:
        if dst.execute("SELECT count(*) FROM items").scalar():
            raise SystemExit("the target already has records; refusing to mix collections")
        for table in TABLES:
            cols = sorted(src.columns(table) & dst.columns(table))
            rows = src.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
            sql = (
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                "ON CONFLICT DO NOTHING"  # e.g. the owner user, created on the target's first start
            )
            for r in rows:
                dst.execute(sql, [r[c] for c in cols])
            copied[table] = len(rows)
        if dst.kind == "postgres":  # explicit ids were inserted: move the counter past them
            dst.execute(
                "SELECT setval(pg_get_serial_sequence('api_calls', 'id'), "
                "COALESCE((SELECT max(id) FROM api_calls), 0) + 1, false)"
            )
    return copied


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--to", required=True, help="target database URL (postgresql://...)")
    ap.add_argument("--from", dest="source", default="data/collection.sqlite", type=Path)
    args = ap.parse_args(argv)
    if not args.source.is_file():
        sys.exit(f"no SQLite collection at {args.source}")
    source = Database.sqlite(args.source)
    target = Database(args.to)
    try:
        with tempfile.TemporaryDirectory() as scratch:  # schema setup wants a photo dir
            copied = migrate(source, target, Path(scratch))
    finally:
        target.close()
    for table, n in copied.items():
        print(f"  {table:14} {n}")
    print(f"Copied into {target}. Set DEADWAX_DATABASE_URL to use it.")


if __name__ == "__main__":
    main()
