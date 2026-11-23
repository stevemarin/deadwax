"""deadwax-data: download Discogs dumps and build the SQLite database.

deadwax-data list                      # dumps available this year
deadwax-data download [--date D]       # fetch + verify (default: latest)
deadwax-data build [--date D]          # parse into data/db/discogs_D.sqlite
deadwax-data update                    # download + build latest, repoint current
deadwax-data signatures [DB]           # (re)learn runout signatures into DB (default current)
deadwax-data musicbrainz [DB]          # artist sort names from MusicBrainz into DB (downloads)
deadwax-data stats [DB]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from . import download as dl
from . import musicbrainz as mb
from .build import KINDS, build

DATA = Path("data")
DUMPS = DATA / "dumps"
DBS = DATA / "db"
CURRENT = DBS / "current.sqlite"


def _date(args) -> str:
    return args.date or dl.latest_date()


def cmd_list(args) -> None:
    for date, files in dl.list_dumps(args.year).items():
        print(date, " ".join(sorted(f.kind for f in files)))


def cmd_download(args) -> None:
    date = _date(args)
    print(f"Dump {date} -> {args.dumps / date}")
    dl.download(date, args.dumps / date, tuple(args.kinds))


def _point_current(db: Path) -> None:
    CURRENT.unlink(missing_ok=True)
    CURRENT.symlink_to(db.name)
    print(f"{CURRENT} -> {db.name}")


def cmd_build(args) -> None:
    date = _date(args)
    out = args.out or DBS / f"discogs_{date}.sqlite"
    build(
        args.dumps / date,
        date,
        out,
        workers=args.workers,
        limit=args.limit,
        kinds=tuple(args.kinds),
        fts=not args.no_fts,
        # the newest MusicBrainz artist dump downloaded (`make musicbrainz` fetches one)
        musicbrainz_dump=max(mb.DUMPS.glob("artist_*.tar.xz"), default=None),
    )
    print(f"Built {out}")
    if args.out is None and args.limit is None:
        _point_current(out)


def cmd_update(args) -> None:
    cmd_download(args)
    cmd_build(args)


def cmd_thin(args) -> None:
    """Serving copy for deployment (see thin.py); data/db/serving.sqlite points at it."""
    from .thin import thin

    src = args.src.resolve()
    out = args.out or DBS / src.name.replace("discogs_", "serving_")
    if out.resolve() == src:
        sys.exit("refusing to overwrite the source DB")
    print(f"Thinning {src.name} -> {out.name}")
    thin(src, out)
    mb = out.stat().st_size / 1e6
    print(f"Built {out} ({mb:,.0f} MB; source {src.stat().st_size / 1e6:,.0f} MB)")
    if args.out is None:
        link = DBS / "serving.sqlite"
        link.unlink(missing_ok=True)
        link.symlink_to(out.name)
        print(f"{link} -> {out.name}")


def cmd_signatures(args) -> None:
    """Runout signatures into an existing DB, without a rebuild (signatures.py)."""
    from .signatures import build as build_signatures

    print(f"Learning runout signatures in {args.db.resolve().name}")
    con = sqlite3.connect(args.db)
    build_signatures(con)
    con.close()


def cmd_musicbrainz(args) -> None:
    """Artist sort names into an existing DB (musicbrainz.py); fetches the latest
    MusicBrainz artist dump unless --dump names one."""
    dump = args.dump or mb.latest_dump()
    print(f"Artist sort names in {args.db.resolve().name} from {dump.name}")
    con = sqlite3.connect(args.db)
    mb.build(con, mb.read_dump(dump), dump=mb.dump_date(dump))
    con.close()


def cmd_stats(args) -> None:
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    for k, v in con.execute("SELECT key, value FROM meta ORDER BY key"):
        print(f"{k:16} {v}")
    vinyl = con.execute("SELECT count(*) FROM releases WHERE is_vinyl = 1").fetchone()[0]
    print(f"{'vinyl_releases':16} {vinyl}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="deadwax-data",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("list")
    s.add_argument("--year", type=int)
    s.set_defaults(fn=cmd_list)

    for name, fn in (("download", cmd_download), ("build", cmd_build), ("update", cmd_update)):
        s = sub.add_parser(name)
        s.add_argument("--date", help="YYYYMMDD (default: latest complete dump)")
        s.add_argument("--dumps", type=Path, default=DUMPS)
        s.add_argument("--kinds", nargs="+", choices=KINDS, default=list(KINDS))
        if name != "download":
            s.add_argument("--out", type=Path)
            s.add_argument("--workers", type=int)
            s.add_argument("--limit", type=int, help="stop each file after ~N records (testing)")
            s.add_argument("--no-fts", action="store_true")
        s.set_defaults(fn=fn)

    s = sub.add_parser("thin", help="serving copy: vinyl releases, only the tables the app reads")
    s.add_argument("--src", type=Path, default=CURRENT)
    s.add_argument("--out", type=Path)
    s.set_defaults(fn=cmd_thin)

    s = sub.add_parser("signatures", help="learn runout signatures into a DB (no rebuild)")
    s.add_argument("db", nargs="?", type=Path, default=CURRENT)
    s.set_defaults(fn=cmd_signatures)

    s = sub.add_parser("musicbrainz", help="artist sort names from MusicBrainz into a DB")
    s.add_argument("db", nargs="?", type=Path, default=CURRENT)
    s.add_argument("--dump", type=Path, help="artist_*.tar.xz (default: latest, downloaded)")
    s.set_defaults(fn=cmd_musicbrainz)

    s = sub.add_parser("stats")
    s.add_argument("db", nargs="?", type=Path, default=CURRENT)
    s.set_defaults(fn=cmd_stats)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
