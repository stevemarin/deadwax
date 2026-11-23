"""How far the identification got: album, edition or pressing (docs/plan-covers-first).

The matcher ranks Discogs releases; this says what its contenders (those within
`TOP_GROUP_MARGIN` of the best) agree on, so a record can be kept at the level the photos
support instead of waiting for someone to pick a release:

- **album**: they share a master (or are one release with no master);
- **edition**: they also share label + catalog number + country;
- **pressing**: one release is left, or entries that are the same pressing entered more
  than once (same catalog number and the same recorded runouts).

A printed country ("Made in England") filters the contenders to that country when any of
them match it. The matcher gives country only 3 points, under the contender window, so
without this it never splits editions; on 300 real releases it turned 61 of 77
album-only results into one edition (step 0 of the plan).

Anything short of a pressing gets a note in plain words saying what's left and what tells
it apart, for the record until its owner chooses to refine it. Pure functions: no DB, no
Claude.
"""

from __future__ import annotations

import re

from deadwax.discogs import normalize as N

from . import pressings
from .match import TOP_GROUP_MARGIN

ALBUM, EDITION, PRESSING = "album", "edition", "pressing"
LEVELS = (ALBUM, EDITION, PRESSING)
MAX_LISTED = 4  # albums / editions named in a note

# Printed forms -> Discogs's country names. Discogs uses 'UK', 'US', 'Germany', and
# compounds like 'UK & Europe' or 'USA & Canada'.
_COUNTRY_ALIASES = {
    "UK": "UK",
    "U K": "UK",
    "ENGLAND": "UK",
    "GREAT BRITAIN": "UK",
    "GB": "UK",
    "BRITAIN": "UK",
    "UNITED KINGDOM": "UK",
    "SCOTLAND": "UK",
    "US": "US",
    "U S": "US",
    "USA": "US",
    "U S A": "US",
    "UNITED STATES": "US",
    "UNITED STATES OF AMERICA": "US",
    "AMERICA": "US",
    "HOLLAND": "NETHERLANDS",
    "THE NETHERLANDS": "NETHERLANDS",
    "WEST GERMANY": "GERMANY",
    "W GERMANY": "GERMANY",
    "WESTERN GERMANY": "GERMANY",
    "GERMAN FEDERAL REPUBLIC": "GERMANY",
    "DEUTSCHLAND": "GERMANY",
    "EEC": "EUROPE",
    "E E C": "EUROPE",
    "EU": "EUROPE",
    "FRANCE": "FRANCE",
    "ITALIA": "ITALY",
    "ESPANA": "SPAIN",
    "NIPPON": "JAPAN",
}
_PRINTED = re.compile(
    r"^(MADE|PRINTED|MANUFACTURED|PRESSED|FABRIQUE|HERGESTELLT)( AND \w+)?( IN)?\s+"
)


def country_key(text: str | None) -> str | None:
    """'Made in England' / 'U.K.' / 'UK' -> 'UK'; 'Printed in U.S.A.' -> 'US'."""
    if not text:
        return None
    t = re.sub(r"[^A-Z ]+", " ", N.fold(text)).strip()
    t = re.sub(r"\s+", " ", _PRINTED.sub("", t)).strip()
    return _COUNTRY_ALIASES.get(t, t) or None


def country_matches(printed: str | None, discogs: str | None) -> bool:
    """Does a release's Discogs country include the printed one ('UK & Europe' has UK)?"""
    want = country_key(printed)
    if not want or not discogs:
        return False
    return any(country_key(part) == want for part in re.split(r"\s*(?:&|,|/)\s*", discogs))


def contenders(cands: list[dict]) -> list[dict]:
    """Candidates (rank order, with 'score') within the margin of the best."""
    if not cands:
        return []
    top = cands[0]["score"]
    return [c for c in cands if top - c["score"] < TOP_GROUP_MARGIN]


def album_key(c: dict) -> int | tuple[str, int]:
    """The master, or the release itself when Discogs has no master for it."""
    return c.get("master_id") or ("release", c["id"])


def _name_key(c: dict) -> str | None:
    """Artist and title folded for comparison (case, punctuation, Discogs' ' (2)')."""
    artist, title = N.strip_discogs_suffix(c.get("artist")), c.get("title")
    if not artist or not title:
        return None
    return re.sub(r"[^A-Z0-9]+", "", N.fold(f"{artist} {title}")) or None


def group_albums(close: list[dict]) -> dict:
    """Album key -> its best-ranked candidate. A release Discogs never put under a master
    joins a candidate master with the same artist and title: it's an entry nobody
    grouped, not another album (Glass Houses: 13 entries under the master, one without)."""
    albums: dict = {}
    for c in close:
        albums.setdefault(album_key(c), c)
    named = {}
    for key, c in albums.items():
        if not isinstance(key, tuple) and (n := _name_key(c)):
            named.setdefault(n, key)
    for key in [k for k in albums if isinstance(k, tuple)]:
        n = _name_key(albums[key])
        if n in named:
            master = named[n]
            first = albums.pop(key)
            # keep the better-ranked of the two as the album's representative
            if close.index(first) < close.index(albums[master]):
                albums[master] = first
    return albums


def edition_label(c: dict) -> str | None:
    """The label and catalog number that place a candidate in an edition: the ones the
    reading matched (a release can list several), else its first (results stored before
    the matcher recorded them)."""
    return c.get("edition_label") or c.get("label")


def edition_catno(c: dict) -> str | None:
    return c.get("edition_catno") or c.get("catno")


def edition_key(c: dict) -> tuple:
    """Label, catalog number, country. Only compared within one album (group_albums), so
    an entry Discogs left without a master still joins its edition."""
    return (
        N.fold(edition_label(c) or "").strip(),
        N.catno_key(edition_catno(c)),
        c.get("country") or None,
    )


def _one_pressing(close: list[dict]) -> bool:
    """One release, or several entries of the same pressing (pressings.groups: same
    catalog number and the same recorded runouts; without runouts we can't tell)."""
    if len(close) == 1:
        return True
    gs = pressings.groups(close)
    return len(gs) == 1 and gs[0]["runouts"] and set(gs[0]["ids"]) == {c["id"] for c in close}


def _album_name(c: dict) -> str:
    return f"{c.get('artist') or '?'} – {c.get('title') or '?'}"


def _edition_name(c: dict) -> str:
    bits = [edition_label(c), edition_catno(c)]
    name = " ".join(b for b in bits if b) or "no label or catalog number"
    return f"{name}, {c['country']}" if c.get("country") else name


def _years(cs: list[dict]) -> str:
    ys = sorted({c["year"] for c in cs if c.get("year")})
    if not ys:
        return ""
    return f" ({ys[0]})" if len(ys) == 1 else f" ({ys[0]}–{ys[-1]})"


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


def assess(
    cands: list[dict],
    *,
    printed_country: str | None = None,
    readings: list | None = None,
    preferred: list[str] | tuple[str, ...] = (),
) -> dict:
    """The level the candidates support (rank order, each with 'score'; the shape
    `service.identify` stores). Returns

        level         'album' | 'edition' | 'pressing' | None
        master_id     the album's master (None: no master, or no level)
        release_id    the pressing (level 'pressing' only; the best-ranked entry)
        edition       {label, catno, country, release_ids} (edition and pressing)
        release_ids   the contenders the level rests on
        country       {printed, applied, preferred?}: the printed country and whether
                      it filtered; `preferred` when the owner's preferred country was
                      assumed instead (nothing printed said where it was made)
        note          plain words: what's left and what tells it apart (None at pressing
                      level from a single entry)
        runouts_checked  a runout (read or typed) was part of the evidence
    """
    out: dict = {
        "level": None,
        "master_id": None,
        "release_id": None,
        "edition": None,
        "release_ids": [],
        "country": None,
        "note": None,
        "runouts_checked": any(text for _, text in readings or []),
    }
    close = contenders(cands)
    if not close:
        return out
    if printed_country:
        same = [c for c in close if country_matches(printed_country, c.get("country"))]
        out["country"] = {"printed": printed_country, "applied": bool(same)}
        if same:
            close = same
    out["release_ids"] = [c["id"] for c in close]

    albums = group_albums(close)
    if len(albums) > 1:
        shown = "; ".join(_album_name(c) for c in list(albums.values())[:MAX_LISTED])
        more = " …" if len(albums) > MAX_LISTED else ""
        out["note"] = f"Could be {len(albums)} albums: {shown}{more}."
        return out
    top = close[0]
    out["level"] = ALBUM
    (key,) = albums
    out["master_id"] = key if not isinstance(key, tuple) else None

    # Nothing printed said where it was made: assume the owner's preferred country (the
    # first one any edition is from), within this album only, and say so in the note.
    assumed = None
    if preferred and not (out["country"] or {}).get("applied"):
        for pref in preferred:
            same = [c for c in close if country_matches(pref, c.get("country"))]
            if same and len(same) < len(close):
                close, assumed = same, pref
                out["release_ids"] = [c["id"] for c in close]
                out["country"] = {
                    **(out["country"] or {"printed": None, "applied": False}),
                    "preferred": pref,
                }
                top = close[0]
                break
            if same:
                break  # they're all from it already: nothing to assume

    editions: dict = {}
    for c in close:
        editions.setdefault(edition_key(c), []).append(c)
    if len(editions) > 1:
        listed = [
            f"{_edition_name(cs[0])}{_years(cs)}" for cs in list(editions.values())[:MAX_LISTED]
        ]
        more = " …" if len(editions) > MAX_LISTED else ""
        firsts = [cs[0] for cs in editions.values()]
        differ = [
            name
            for name, key in (
                ("label", lambda c: N.fold(edition_label(c) or "").strip()),
                ("catalog number", lambda c: N.catno_key(edition_catno(c))),
                ("country", lambda c: c.get("country")),
            )
            if len({key(c) for c in firsts}) > 1
        ]
        tell = f" They differ by {_and(differ)}." if differ else ""
        hint = ""
        printed = (out["country"] or {}).get("printed")
        if printed and not out["country"]["applied"]:
            hint = f" None of them is from “{printed}” as printed."
        elif not printed:
            hint = " A “Made in …” on the back or label would narrow it."
        out["note"] = (
            f"Album: {_album_name(top)}. {_plural(len(editions), 'possible edition')}: "
            f"{'; '.join(listed)}{more}.{tell}{hint}"
        )
        return _assumed(out, assumed)

    out["level"] = EDITION
    out["edition"] = {
        "label": edition_label(top),
        "catno": edition_catno(top),
        "country": top.get("country"),
        "release_ids": [c["id"] for c in close],
    }
    covers_only = not out["runouts_checked"]
    if _one_pressing(close):
        out["level"] = PRESSING
        out["release_id"] = top["id"]
        notes = []
        if len(close) > 1:
            notes.append(f"Discogs lists this pressing {len(close)} times.")
        if covers_only:
            notes.append("Matched from the photos; the runouts weren't checked.")
        out["note"] = " ".join(notes) or None
        return _assumed(out, assumed)
    differ = pressings.differences(close, [c["id"] for c in close], readings)
    tell = (
        f" They differ by {'; '.join(differ)}."
        if differ
        else " Discogs records nothing that tells them apart."
    )
    out["note"] = (
        f"Edition: {_edition_name(top)}. "
        f"{_plural(len(close), 'possible pressing')}{_years(close)}.{tell} "
        "Refine with the runouts, or keep it at this edition if yours isn't in Discogs."
    )
    return _assumed(out, assumed)


def _assumed(out: dict, country: str | None) -> dict:
    """Say in the note that the country was assumed from the owner's preference."""
    if country:
        said = (
            f"Assumed {country}, your preferred country: nothing in the photos said where "
            "it was made."
        )
        out["note"] = f"{said} {out['note']}" if out["note"] else said
    return out
