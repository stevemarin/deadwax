"""Artist sort names ("Cooper, Alice", "Beatles, The", "Steely Dan"), with help from
MusicBrainz.

Discogs has no sort names and only a weak person/group signal (groups list members).
MusicBrainz's artist dump (CC0 core data: name, sort name, type) links most artists that
matter to their Discogs id: 79% of vinyl releases' artists, 95% of artists with ≥50 vinyl
releases (measured 2026-11-21). It's used at build time only; the app never calls it.

Rules, in order:

1. A group named after someone in it is filed as that person: the Alice Cooper band
   (its member Vincent Furnier is also credited as "Alice Cooper") → "Cooper, Alice".
   Jethro Tull has no member by that name, so it stays "Jethro Tull".
2. Linked to MusicBrainz: its sort name says where the name splits, applied to the
   Discogs spelling (MusicBrainz's own spellings — "Chopin, Fryderyk", "Česká
   filharmonie" — aren't what's on the sleeve). A sort name without a comma means "as
   written" (Little Richard, Prince, Steely Dan).
3. Otherwise Discogs: an artist with members is a group, one with a real name or in a
   group is a person ("Last, First"); with neither, as written. Groups and as-written
   names only move a leading article ("The Beatles" → "Beatles, The").

    mb_artists   Discogs artist id -> MusicBrainz id, name, sort name, type (raw)
    artist_sort  every Discogs artist -> sort name, kind, source

    deadwax-data musicbrainz [DB]      # download the latest artist dump if needed, build
    make musicbrainz
"""

from __future__ import annotations

import json
import re
import sqlite3
import tarfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx

TABLES = ("mb_artists", "artist_sort")
DUMPS = Path("data/musicbrainz")
BASE = "https://data.metabrainz.org/pub/musicbrainz/data/json-dumps"

DDL = """
-- main. everywhere: thin.py runs this with the source DB attached
DROP TABLE IF EXISTS main.mb_artists;
DROP TABLE IF EXISTS main.artist_sort;
CREATE TABLE main.mb_artists (
    discogs_id INTEGER,
    mbid       TEXT,
    name       TEXT,
    sort_name  TEXT,
    type       TEXT     -- Person, Group, Orchestra, Choir, Character, Other or NULL
);
CREATE TABLE main.artist_sort (
    artist_id INTEGER PRIMARY KEY,
    sort_name TEXT,
    kind      TEXT,     -- 'person' | 'group' | NULL (unknown: filed as written)
    source    TEXT      -- 'musicbrainz' | 'member' (rule 1) | 'discogs'
);
CREATE INDEX main.ix_mb_artists ON mb_artists(discogs_id);
"""

_DISCOGS = re.compile(r"discogs\.com/(?:[a-z]{2}/)?artist/(\d+)")
_NUMBERED = re.compile(r"\s+\(\d+\)$")  # Discogs disambiguation: "Alice Cooper (2)"
ARTICLES = ("The", "A", "An")
_SEVERAL = re.compile(r"[&,+/]| (and|y|und|et|with|feat\.?|featuring|vs\.?) ", re.IGNORECASE)
_SUFFIXES = {"JR", "JR.", "SR", "SR.", "II", "III", "IV"}
PERSON_TYPES = {"Person", "Character"}


# -- download -------------------------------------------------------------------------


def _client() -> httpx.Client:
    return httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(60.0, read=300.0),
        headers={"User-Agent": "vinyl-collection-ingest/0.1"},
    )


def latest_dump(dest: Path = DUMPS, log: Callable[[str], None] = print) -> Path:
    """The newest artist dump, downloaded into `dest` unless already there."""
    with _client() as c:
        date = c.get(f"{BASE}/LATEST").raise_for_status().text.strip()
        path = dest / f"artist_{date}.tar.xz"
        if path.exists():
            return path
        dest.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        log(f"Downloading MusicBrainz artist dump {date}…")
        with c.stream("GET", f"{BASE}/{date}/artist.tar.xz") as r:
            r.raise_for_status()
            with open(part, "wb") as fh:
                fh.writelines(r.iter_raw(1 << 20))
    part.rename(path)
    return path


def dump_date(path: Path) -> str:
    return path.name.removeprefix("artist_").removesuffix(".tar.xz")


# -- parse ----------------------------------------------------------------------------


def iter_links(lines: Iterator[bytes | str]) -> Iterator[tuple[int, str, str, str, str | None]]:
    """(discogs_id, mbid, name, sort_name, type) for each MusicBrainz artist line that
    links a Discogs artist page (an artist can link several)."""
    for line in lines:
        a = json.loads(line)
        ids = set()
        for rel in a.get("relations") or ():
            m = _DISCOGS.search((rel.get("url") or {}).get("resource") or "")
            if m:
                ids.add(int(m.group(1)))
        for i in sorted(ids):
            yield i, a["id"], a.get("name") or "", a.get("sort-name") or "", a.get("type")


def read_dump(path: Path) -> Iterator[tuple[int, str, str, str, str | None]]:
    with tarfile.open(path, "r|xz") as tar:
        for member in tar:
            if member.name == "mbdump/artist":
                fh = tar.extractfile(member)
                assert fh is not None
                yield from iter_links(fh)
                return
    raise ValueError(f"{path}: no mbdump/artist in the archive")


# -- sort names -----------------------------------------------------------------------


def base_name(name: str) -> str:
    """The Discogs name without its "(2)" disambiguation."""
    return _NUMBERED.sub("", name or "").strip()


def _key(s: str) -> str:
    """For finding MusicBrainz's surname in the Discogs spelling: case, hyphen kinds."""
    return s.casefold().replace("‐", "-").replace("–", "-")


def article_moved(name: str) -> str:
    """'The Beatles' -> 'Beatles, The'; anything else as written."""
    first, _, rest = name.partition(" ")
    if rest and first in ARTICLES:
        return f"{rest}, {first}"
    return name


def person_sorted(name: str) -> str:
    """'Bob Dylan' -> 'Dylan, Bob'; 'Johann Strauss Jr.' -> 'Strauss, Johann Jr.'.
    Names that read as more than one person ('&', 'And', 'Y Su ...', commas) stay as
    written."""
    if _SEVERAL.search(name):
        return name
    words = name.split()
    suffix: list[str] = []
    while len(words) > 2 and words[-1].upper() in _SUFFIXES:
        suffix.insert(0, words.pop())
    if len(words) < 2:
        return name
    return " ".join([f"{words[-1]},", *words[:-1], *suffix])


def guided(name: str, mb_sort: str) -> str | None:
    """MusicBrainz's split applied to the Discogs spelling: the part before its comma
    ('Marley' of 'Marley, Bob & The Wailers') moves to the front. None when the sort
    name has no comma or that part isn't in the Discogs name."""
    head = mb_sort.split(", ", 1)[0].strip()
    if ", " not in mb_sort or not head:
        return None
    k, h = _key(name), _key(head)
    for m in re.finditer(re.escape(h), k):
        i, j = m.start(), m.end()
        if i == 0 or k[i - 1] != " " or (j < len(k) and k[j].isalnum()):
            continue
        pre, post = name[:i].strip(), name[j:].strip()
        article = ""
        first, _, rest = pre.partition(" ")
        if first in ARTICLES and rest:  # 'The Dave Brubeck Quartet'
            pre, article = rest, first
        elif first in ARTICLES:  # 'The Beatles'
            pre, article = "", first
        out = name[i:j] + (f", {pre}" if pre else "") + (f" {post}" if post else "")
        return f"{out}, {article}" if article else out
    return None


def sort_name(
    name: str, mb: tuple[str, str | None] | None, *, has_members: bool, personal: bool
) -> tuple[str, str | None, str]:
    """(sort name, kind, source) for one artist (rules 2 and 3 of the module doc).
    `mb`: MusicBrainz (sort name, type); `personal`: has a real name or is in a group."""
    n = base_name(name)
    if mb is not None:
        mb_sort, mb_type = mb
        kind = "person" if mb_type in PERSON_TYPES else "group" if mb_type else None
        g = guided(n, mb_sort)
        if g:
            return g, kind, "musicbrainz"
        if ", " not in mb_sort:  # as written: Little Richard, Prince, Steely Dan
            return article_moved(n), kind, "musicbrainz"
        return (person_sorted(n) if kind == "person" else article_moved(n)), kind, "musicbrainz"
    if has_members:
        return article_moved(n), "group", "discogs"
    if personal:
        return person_sorted(n), "person", "discogs"
    return article_moved(n), None, "discogs"


# -- build ----------------------------------------------------------------------------


def _named_after_member(con: sqlite3.Connection) -> dict[int, int]:
    """Group id -> the member (or the member's alias) that has the group's name."""
    con.create_function("base_name", 1, lambda s: _key(base_name(s)), deterministic=True)
    rows = con.execute(
        """SELECT g.id, m.member_id FROM main.artists g
             JOIN main.artist_members m ON m.group_id = g.id
            WHERE base_name(m.name) = base_name(g.name)
           UNION ALL
           SELECT g.id, al.alias_id FROM main.artists g
             JOIN main.artist_members m ON m.group_id = g.id
             JOIN main.artist_aliases al ON al.artist_id = m.member_id
            WHERE base_name(al.name) = base_name(g.name)"""
    ).fetchall()
    out: dict[int, int] = {}
    for g, person in rows:
        if g != person:
            out.setdefault(g, person)
    return out


def build(
    con: sqlite3.Connection,
    links: Iterator[tuple[int, str, str, str, str | None]],
    *,
    dump: str = "",
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Write mb_artists and artist_sort into `con` (a full Discogs DB)."""
    t = time.time()
    con.executescript(DDL)
    con.executemany("INSERT INTO main.mb_artists VALUES (?, ?, ?, ?, ?)", links)
    counts = {"mb_artists": con.execute("SELECT count(*) FROM main.mb_artists").fetchone()[0]}
    log(f"  mb_artists        {counts['mb_artists']:>12,}  ({time.time() - t:.0f}s)")

    t = time.time()
    mb: dict[int, tuple[str, str | None]] = {}
    for did, sort, typ in con.execute(
        "SELECT discogs_id, sort_name, type FROM main.mb_artists ORDER BY discogs_id, mbid"
    ):
        # Linked from several MusicBrainz artists (0.1% of releases): the first with a type
        if did not in mb or (mb[did][1] is None and typ):
            mb[did] = (sort, typ)
    groups = {g for (g,) in con.execute("SELECT DISTINCT group_id FROM main.artist_members")}
    in_group = {m for (m,) in con.execute("SELECT DISTINCT member_id FROM main.artist_members")}
    after_member = _named_after_member(con)

    rows: dict[int, tuple[str, str | None, str]] = {}
    real: set[int] = set()
    names: dict[int, str] = {}
    for aid, name, realname in con.execute("SELECT id, name, realname FROM main.artists"):
        if realname:
            real.add(aid)
        if aid in after_member:
            names[aid] = base_name(name)
        rows[aid] = sort_name(
            name,
            mb.get(aid),
            has_members=aid in groups,
            personal=bool(realname) or aid in in_group,
        )
    for g, person in after_member.items():  # rule 1
        if g not in rows or person not in rows:
            continue
        # Only a real person: one-person projects ('Satanic Malfunctions', whose sole
        # member has the same name and nothing else) stay as written.
        if (mb.get(person) or ("", None))[1] not in PERSON_TYPES and person not in real:
            continue
        p_sort = rows[person][0]  # the person's split, on the group's own spelling
        n = names[g]
        sort = guided(n, p_sort) or (person_sorted(n) if ", " in p_sort else n)
        rows[g] = (sort, "person", "member")
    con.executemany(
        "INSERT INTO main.artist_sort VALUES (?, ?, ?, ?)",
        ((a, *r) for a, r in rows.items()),
    )
    if dump:
        con.execute(
            "INSERT OR REPLACE INTO main.meta(key, value) VALUES ('musicbrainz_dump', ?)", (dump,)
        )
    con.commit()
    counts["artist_sort"] = len(rows)
    counts["named_after_member"] = sum(1 for r in rows.values() if r[2] == "member")
    log(
        f"  artist_sort       {len(rows):>12,}  ({counts['named_after_member']:,} named after a "
        f"member; {time.time() - t:.0f}s)"
    )
    return counts
