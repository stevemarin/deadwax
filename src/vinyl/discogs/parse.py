"""Turn Discogs dump XML elements into table rows.

Each `parse_<kind>` function takes one lxml element (<release>, <master>,
<artist>, <label>) and returns {table_name: [row_tuple, ...]} matching the
column order in schema.COLUMNS.

`iter_chunks` splits the decompressed stream into byte chunks of whole records
so parsing can run in worker processes. The dumps write one record per line, so a
record ends at '</tag>' followed by a newline. The newline matters: label records
contain nested <label> elements (sublabels), and element text is XML-escaped, so
'</label>\n' only occurs at a record boundary.
"""

from __future__ import annotations

import gzip
import re
from collections import defaultdict
from collections.abc import Callable, Iterator
from typing import BinaryIO

from lxml import etree

from . import normalize as N

Rows = dict[str, list[tuple]]


def _t(el, path: str) -> str | None:
    """Text of a child element, stripped; None if missing/empty."""
    child = el.find(path)
    if child is None or child.text is None:
        return None
    s = child.text.strip()
    return s or None


_INT64 = 2**63 - 1


def _int(value) -> int | None:
    """Parse an int; None for junk. Hand-entered dump data includes values beyond
    SQLite's 64-bit range (seen ~5.6M releases into the 2026-11 dump), which would
    abort the whole build, so out-of-range values are dropped too."""
    if value is None:
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if -_INT64 <= n <= _INT64 else None


def _texts(el, path: str) -> list[str]:
    return [c.text.strip() for c in el.iterfind(path) if c.text and c.text.strip()]


def _videos(kind: str, entity_id: int, el, rows: Rows) -> None:
    for v in el.iterfind("videos/video"):
        rows["videos"].append(
            (kind, entity_id, v.get("src"), _t(v, "title"), _int(v.get("duration")))
        )


def _artist_credits(el, path: str) -> list[tuple]:
    """(position, artist_id, name, anv, join, role) for each <artist> under path."""
    out = []
    for i, a in enumerate(el.iterfind(path)):
        out.append(
            (i, _int(_t(a, "id")), _t(a, "name"), _t(a, "anv"), _t(a, "join"), _t(a, "role"))
        )
    return out


def artists_display(credits: list[tuple]) -> str | None:
    """Build 'Simon & Garfunkel' style display from credits, using ANV when present
    and dropping Discogs' ' (2)' disambiguation suffix."""
    parts: list[str] = []
    for i, (_pos, _id, name, anv, join, _role) in enumerate(credits):
        shown = anv or N.strip_discogs_suffix(name) or ""
        parts.append(shown)
        if join and i < len(credits) - 1:
            parts.append(f" {join} " if join != "," else ", ")
        elif i < len(credits) - 1:
            parts.append(", ")
    s = "".join(parts).strip()
    return s or None


# -- artists -----------------------------------------------------------------


def parse_artist(el) -> Rows:
    rows: Rows = defaultdict(list)
    aid = _int(_t(el, "id"))
    if aid is None:
        return rows
    rows["artists"].append(
        (aid, _t(el, "name"), _t(el, "realname"), _t(el, "profile"), _t(el, "data_quality"))
    )
    for name in _texts(el, "namevariations/name"):
        rows["artist_namevariations"].append((aid, name))
    for a in el.iterfind("aliases/name"):
        rows["artist_aliases"].append((aid, _int(a.get("id")), (a.text or "").strip() or None))
    for m in el.iterfind("members/name"):
        rows["artist_members"].append((aid, _int(m.get("id")), (m.text or "").strip() or None))
    for url in _texts(el, "urls/url"):
        rows["artist_urls"].append((aid, url))
    return rows


# -- labels ------------------------------------------------------------------


def parse_label(el) -> Rows:
    rows: Rows = defaultdict(list)
    lid = _int(_t(el, "id"))
    if lid is None:
        return rows
    parent = el.find("parentLabel")
    rows["labels"].append(
        (
            lid,
            _t(el, "name"),
            _t(el, "contactinfo"),
            _t(el, "profile"),
            _t(el, "data_quality"),
            _int(parent.get("id")) if parent is not None else None,
            (parent.text or "").strip() or None if parent is not None else None,
        )
    )
    for url in _texts(el, "urls/url"):
        rows["label_urls"].append((lid, url))
    return rows


# -- masters -----------------------------------------------------------------


def parse_master(el) -> Rows:
    rows: Rows = defaultdict(list)
    mid = _int(el.get("id"))
    if mid is None:
        return rows
    year = _int(_t(el, "year"))
    rows["masters"].append(
        (
            mid,
            _t(el, "title"),
            year if year else None,  # dump uses 0 for unknown
            _int(_t(el, "main_release")),
            _t(el, "notes"),
            _t(el, "data_quality"),
        )
    )
    for c in _artist_credits(el, "artists/artist"):
        rows["master_artists"].append((mid, *c))
    for g in _texts(el, "genres/genre"):
        rows["master_genres"].append((mid, g))
    for s in _texts(el, "styles/style"):
        rows["master_styles"].append((mid, s))
    _videos("master", mid, el, rows)
    return rows


# -- releases ----------------------------------------------------------------


def _format_summary(formats: list[tuple]) -> str | None:
    """[(name, qty, text, descriptions)] -> '2×Vinyl (LP, Album), CD (Album)'."""
    parts = []
    for name, qty, text, descs in formats:
        s = f"{qty}×{name}" if qty and qty > 1 else (name or "")
        details = [d for d in descs if d]
        if text:
            details.append(text)
        if details:
            s += f" ({', '.join(details)})"
        parts.append(s)
    return ", ".join(p for p in parts if p) or None


def _parse_tracks(rid: int, el, rows: Rows) -> None:
    idx = 0

    def add(track, parent_idx):
        nonlocal idx
        my_idx = idx
        idx += 1
        rows["release_tracks"].append(
            (
                rid,
                my_idx,
                parent_idx,
                _t(track, "position"),
                _t(track, "title"),
                _t(track, "duration"),
            )
        )
        for kind, path in (("main", "artists/artist"), ("extra", "extraartists/artist")):
            for _pos, aid, name, anv, join, role in _artist_credits(track, path):
                rows["release_track_artists"].append(
                    (rid, my_idx, kind, aid, name, anv, join, role)
                )
        for sub in track.iterfind("sub_tracks/track"):
            add(sub, my_idx)

    for track in el.iterfind("tracklist/track"):
        add(track, None)


def parse_release(el) -> Rows:
    rows: Rows = defaultdict(list)
    rid = _int(el.get("id"))
    if rid is None:
        return rows

    credits = _artist_credits(el, "artists/artist")
    for c in credits:
        rows["release_artists"].append((rid, *c))

    formats = []
    is_vinyl = False
    vinyl_discs = 0
    for i, f in enumerate(el.iterfind("formats/format")):
        name = f.get("name")
        qty = _int(f.get("qty"))
        text = (f.get("text") or "").strip() or None
        descs = _texts(f, "descriptions/description")
        formats.append((name, qty, text, descs))
        rows["release_formats"].append((rid, i, name, qty, text, "; ".join(descs) or None))
        if name == "Vinyl":
            is_vinyl = True
            vinyl_discs += qty or 1

    master = el.find("master_id")
    released = _t(el, "released")
    rows["releases"].append(
        (
            rid,
            el.get("status"),
            _t(el, "title"),
            _t(el, "country"),
            released,
            N.parse_year(released),
            _t(el, "notes"),
            _t(el, "data_quality"),
            _int(master.text) if master is not None else None,
            (1 if master.get("is_main_release") == "true" else 0) if master is not None else None,
            artists_display(credits),
            _format_summary(formats),
            1 if is_vinyl else 0,
            vinyl_discs or None,
        )
    )

    for i, lab in enumerate(el.iterfind("labels/label")):
        catno = (lab.get("catno") or "").strip() or None
        rows["release_labels"].append(
            (rid, i, _int(lab.get("id")), lab.get("name"), catno, N.catno_key(catno))
        )
    for s in el.iterfind("series/series"):
        rows["release_series"].append(
            (rid, _int(s.get("id")), s.get("name"), (s.get("catno") or "").strip() or None)
        )
    for a in el.iterfind("extraartists/artist"):
        rows["release_extraartists"].append(
            (rid, _int(_t(a, "id")), _t(a, "name"), _t(a, "anv"), _t(a, "role"), _t(a, "tracks"))
        )
    for g in _texts(el, "genres/genre"):
        rows["release_genres"].append((rid, g))
    for s in _texts(el, "styles/style"):
        rows["release_styles"].append((rid, s))

    _parse_tracks(rid, el, rows)

    for ident in el.iterfind("identifiers/identifier"):
        id_type = ident.get("type")
        value = ident.get("value")
        rows["release_identifiers"].append(
            (
                rid,
                id_type,
                (ident.get("description") or "").strip() or None,
                value,
                N.identifier_key(id_type, value),
            )
        )
    for c in el.iterfind("companies/company"):
        rows["release_companies"].append(
            (
                rid,
                _int(_t(c, "id")),
                _t(c, "name"),
                _t(c, "catno"),
                _int(_t(c, "entity_type")),
                _t(c, "entity_type_name"),
            )
        )
    _videos("release", rid, el, rows)
    return rows


# -- streaming ---------------------------------------------------------------

PARSERS: dict[str, tuple[str, Callable]] = {
    # dump kind -> (record tag, parser)
    "artists": ("artist", parse_artist),
    "labels": ("label", parse_label),
    "masters": ("master", parse_master),
    "releases": ("release", parse_release),
}


def open_dump(path) -> BinaryIO:
    return gzip.open(path, "rb") if str(path).endswith(".gz") else open(path, "rb")


def iter_chunks(
    stream: BinaryIO, tag: str, records_per_chunk: int = 2000, read_size: int = 1 << 22
) -> Iterator[bytes]:
    """Yield byte chunks each holding up to `records_per_chunk` complete records,
    split on the '</tag>\\n' boundary. Leading root tags are dropped by the parser."""
    end = f"</{tag}>\n".encode()
    buf = bytearray()
    scanned = 0  # bytes of buf already searched; some single records are many MB
    pending: list[bytes] = []
    count = 0
    while True:
        data = stream.read(read_size)
        if not data:
            break
        buf += data
        start = 0
        search_from = max(0, scanned - len(end) + 1)  # boundary may straddle reads
        while True:
            i = buf.find(end, search_from)
            if i < 0:
                break
            stop = i + len(end)
            pending.append(bytes(buf[start:stop]))
            start = search_from = stop
            count += 1
            if count >= records_per_chunk:
                yield b"".join(pending)
                pending, count = [], 0
        del buf[:start]
        scanned = len(buf)
    if f"</{tag}>".encode() in buf:
        pending.append(bytes(buf))  # last record without trailing newline; root tag trimmed later
    if pending:
        yield b"".join(pending)


def parse_chunk(kind: str, chunk: bytes) -> tuple[int, Rows]:
    """Parse a chunk of records -> (record count, merged rows). Runs in workers."""
    tag, parser = PARSERS[kind]
    # The first chunk starts with '<?xml ...?>' and/or the '<releases>' root tag;
    # strip anything before the first record.
    m = re.search(rb"<" + tag.encode() + rb"[\s>]", chunk)
    if m is None:
        return 0, {}
    last = chunk.rfind(f"</{tag}>".encode())
    chunk = chunk[m.start() : last + len(tag) + 3]
    root = etree.fromstring(
        b"<root>" + chunk + b"</root>", parser=etree.XMLParser(huge_tree=True, recover=False)
    )
    merged: Rows = defaultdict(list)
    n = 0
    for el in root.iterchildren(tag):
        for table, rs in parser(el).items():
            merged[table].extend(rs)
        n += 1
    return n, dict(merged)
