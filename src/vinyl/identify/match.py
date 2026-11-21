"""Turn what was read off the photos into ranked Discogs release candidates.

Retrieval casts a wide net (barcode, catalog numbers, artist/title text search);
scoring then compares each candidate against everything that was read, and
records human-readable reasons so the UI can show *why* something matched.

Scores are additive evidence points, not probabilities:
    barcode 50 · catalog number 30 (+8 with label) · mono/stereo +8/-15 ·
    pressing details (notes, label design, addresses, rights society) up to 15 · runout up to 30 (mostly on the tokens that
    differ between candidates) · artist/title up to 30 ·
    tracks up to 10 · disc count ±5/10 · year 3 · country 3
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

from vinyl.discogs import normalize as N


@dataclass
class Evidence:
    """Everything known about the record in hand, from any source."""

    barcodes: list[str] = field(default_factory=list)
    catnos: list[str] = field(default_factory=list)
    label_names: list[str] = field(default_factory=list)
    artist: str | None = None
    title: str | None = None
    runouts: list[str] = field(default_factory=list)
    tracks: list[str] = field(default_factory=list)
    disc_count: int | None = None
    year: int | None = None
    country: str | None = None
    mono_stereo: str | None = None  # 'mono' | 'stereo'
    # free-text pressing details: label design, addresses, rights society, price
    # codes, format notes. Matched against Discogs notes/identifiers/companies.
    descriptors: list[str] = field(default_factory=list)

    @classmethod
    def from_extraction(cls, data: dict | None, barcodes: list[str] = ()) -> "Evidence":
        d = data or {}
        catnos = list(d.get("catalog_numbers") or [])
        catnos += [lab["catno"] for lab in d.get("labels") or [] if lab.get("catno")]
        bcs = list(barcodes)
        if d.get("barcode_digits"):
            bcs.append(d["barcode_digits"])
        return cls(
            barcodes=bcs,
            catnos=catnos,
            label_names=[lab["name"] for lab in d.get("labels") or [] if lab.get("name")],
            artist=d.get("artist"),
            title=d.get("title"),
            runouts=[m["text"] for m in d.get("matrix") or [] if m.get("text")],
            tracks=[t["title"] for t in d.get("tracks") or [] if t.get("title")],
            disc_count=d.get("disc_count"),
            year=d.get("year"),
            country=d.get("country"),
            mono_stereo=d.get("mono_stereo")
            if d.get("mono_stereo") in ("mono", "stereo")
            else None,
            descriptors=[
                x
                for x in [
                    d.get("label_design"),
                    d.get("format_notes"),
                    d.get("rights_society"),
                    *(d.get("printed_addresses") or []),
                    *(d.get("other_text") or []),
                ]
                if x
            ],
        )

    def is_empty(self) -> bool:
        return not (self.barcodes or self.catnos or self.artist or self.title or self.runouts)


@dataclass
class Candidate:
    release_id: int
    score: float
    reasons: list[str]
    summary: dict


def _sim(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    a, b = N.fold(a), N.fold(b)
    if a == b:
        return 1.0
    # containment counts strongly: 'THE BEATLES' vs 'BEATLES, THE'
    if a in b or b in a:
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


def _runout_sim(read: str, known: str) -> float:
    """Similarity of a (possibly partial) runout reading to a Discogs runout string.
    '?' in the reading is a wildcard-ish gap; compare compact alphanumeric forms."""
    r = N.runout_key(read.replace("?", "")) or ""
    k = N.runout_key(known) or ""
    if not r or not k:
        return 0.0
    if r == k:
        return 1.0
    if len(r) >= 5 and (r in k or k in r):
        return 0.9
    return SequenceMatcher(None, r, k).ratio()


# -- retrieval ---------------------------------------------------------------


def _retrieve(con: sqlite3.Connection, ev: Evidence, limit: int) -> set[int]:
    ids: set[int] = set()
    for bc in {N.barcode_key(b) for b in ev.barcodes} - {None}:
        ids.update(
            r[0]
            for r in con.execute(
                "SELECT release_id FROM release_identifiers WHERE type='Barcode' AND value_key=?",
                (bc,),
            )
        )
        # printed digits are sometimes entered without the check digit, or vice versa
        # (range query rather than LIKE so it uses the value_key index; ':' sorts after digits)
        if len(bc) >= 11:
            ids.update(
                r[0]
                for r in con.execute(
                    "SELECT release_id FROM release_identifiers WHERE type='Barcode' "
                    "AND (value_key = ? OR (value_key > ? AND value_key < ?))",
                    (bc[:-1], bc, bc + ":"),
                )
            )
    for ck in {N.catno_key(c) for c in ev.catnos} - {None}:
        ids.update(
            r[0]
            for r in con.execute(
                "SELECT release_id FROM release_labels WHERE catno_key=? LIMIT 500", (ck,)
            )
        )
    words = " ".join(filter(None, [ev.artist, ev.title]))
    terms = [w for w in N.fold(words).split() if len(w) > 1 and w.isalnum()]
    if terms:
        q = " ".join(f'"{t}"' for t in terms[:10])
        ids.update(
            r[0]
            for r in con.execute(
                "SELECT f.rowid FROM release_fts f JOIN releases r ON r.id=f.rowid AND r.is_vinyl=1 "
                "WHERE release_fts MATCH ? ORDER BY rank LIMIT ?",
                (q, limit),
            )
        )
    return ids


# -- scoring -----------------------------------------------------------------


def _load(con: sqlite3.Connection, rid: int) -> dict:
    r = con.execute(
        "SELECT id, title, artists_display, year, country, format_summary, vinyl_discs, "
        "is_vinyl, master_id FROM releases WHERE id=?",
        (rid,),
    ).fetchone()
    if r is None:
        return {}
    keys = (
        "id",
        "title",
        "artist",
        "year",
        "country",
        "format_summary",
        "vinyl_discs",
        "is_vinyl",
        "master_id",
    )
    d = dict(zip(keys, r))
    d["labels"] = con.execute(
        "SELECT name, catno, catno_key FROM release_labels WHERE release_id=? ORDER BY position",
        (rid,),
    ).fetchall()
    ids = con.execute(
        "SELECT type, description, value, value_key FROM release_identifiers WHERE release_id=?",
        (rid,),
    ).fetchall()
    d["barcode_keys"] = {k for t, _, _, k in ids if t == "Barcode" and k}
    d["runouts"] = [(desc, v) for t, desc, v, _ in ids if t == "Matrix / Runout" and v]
    d["tracks"] = [
        t for (t,) in con.execute("SELECT title FROM release_tracks WHERE release_id=?", (rid,))
    ]
    formats = con.execute(
        "SELECT descriptions, text FROM release_formats WHERE release_id=?", (rid,)
    ).fetchall()
    fmt_words = {
        w
        for desc, text in formats
        for w in N.fold(f"{desc or ''} {text or ''}").replace(";", " ").split()
    }
    d["mono_stereo"] = (
        "mono"
        if "MONO" in fmt_words and "STEREO" not in fmt_words
        else "stereo"
        if "STEREO" in fmt_words and "MONO" not in fmt_words
        else None
    )
    notes = con.execute("SELECT notes FROM releases WHERE id=?", (rid,)).fetchone()[0] or ""
    other_ids = [
        f"{t} {desc or ''} {v}"
        for t, desc, v, _ in ids
        if t not in ("Barcode", "Matrix / Runout") and v
    ]
    companies = [
        f"{n} {role or ''}"
        for n, role in con.execute(
            "SELECT name, entity_type_name FROM release_companies WHERE release_id=?", (rid,)
        )
    ]
    d["detail_terms"] = _terms(
        " ".join([notes, *other_ids, *companies, *(f"{a or ''} {b or ''}" for a, b in formats)])
    )
    return d


_STOP = {
    "WITH",
    "FROM",
    "THIS",
    "THAT",
    "LABEL",
    "LABELS",
    "SIDE",
    "SIDES",
    "RECORD",
    "RECORDS",
    "RELEASE",
    "PRESSING",
    "COVER",
    "SLEEVE",
    "BACK",
    "FRONT",
    "TEXT",
    "PRINTED",
    "VINYL",
    "ALBUM",
    "THE",
    "AND",
    "HAVE",
    "WERE",
    "ALSO",
    "ONLY",
    "SOME",
    "COPIES",
    "VERSION",
}


def _terms(text: str) -> set[str]:
    """Distinctive words: >= 4 letters, or anything with a digit (years, codes)."""
    words = re.findall(r"[0-9A-Z]+", N.fold(text))
    return {w for w in words if (len(w) >= 4 or any(c.isdigit() for c in w)) and w not in _STOP}


def _tokens(s: str) -> list[str]:
    return [t for t in N.runout_tokens(s) if t != "?"]


def _tok_eq(a: str, b: str) -> bool:
    """Tokens agree if equal, or one is a prefix of the other (partial reads:
    'PIT' ~ 'PITMAN', '3135' ~ '31350')."""
    return a == b or (min(len(a), len(b)) >= 2 and (a.startswith(b) or b.startswith(a)))


def _common_runout_tokens(cands: list[dict]) -> set[str]:
    """Tokens present in every candidate's runouts — usually the catalog-number
    part of the matrix, which says nothing about *which* pressing it is."""
    sets = [{t for _, v in d["runouts"] for t in _tokens(v)} for d in cands if d["runouts"]]
    if len(sets) < 2:
        return set()
    return set.intersection(*sets)


def _runout_points(readings: list[str], d: dict, common: set[str]) -> tuple[float, int, str]:
    """Score runout readings against a candidate, mostly on the tokens that differ
    between candidates (lacquer suffix, mastering/plant stamps, symbols).
    Returns (points up to 30, readings that matched, a differing token for display)."""
    cand_tokens = {t for _, v in d["runouts"] for t in _tokens(v)}
    total, matched, differs = 0.0, 0, ""
    for r in readings:
        sim = max(_runout_sim(r, v) for _, v in d["runouts"])
        distinct = [t for t in _tokens(r) if not any(_tok_eq(t, c) for c in common)]
        if distinct:
            hits = [t for t in distinct if any(_tok_eq(t, c) for c in cand_tokens)]
            frac = len(hits) / len(distinct)
            if frac == 0 and not differs:
                differs = distinct[0]
        else:
            frac = sim  # nothing distinctive was read; fall back to overall similarity
        total += 8 * sim + 22 * frac
        matched += frac >= 0.75
    return total / len(readings), matched, differs


def _score(
    ev: Evidence,
    d: dict,
    common_tokens: set[str] = frozenset(),
    common_details: set[str] = frozenset(),
) -> tuple[float, list[str]]:
    score, why = 0.0, []

    ev_bcs = {N.barcode_key(b) for b in ev.barcodes} - {None}
    if ev_bcs and any(
        b in d["barcode_keys"]
        or b[:-1] in d["barcode_keys"]
        or any(k.startswith(b) for k in d["barcode_keys"])
        for b in ev_bcs
    ):
        score += 50
        why.append("barcode matches")

    ev_cats = {N.catno_key(c) for c in ev.catnos} - {None}
    cat_hit = [lab for lab in d["labels"] if lab[2] and lab[2] in ev_cats]
    if cat_hit:
        score += 30
        why.append(f"catalog number {cat_hit[0][1]}")
        if any(_sim(n, lab[0]) > 0.8 for n in ev.label_names for lab in cat_hit):
            score += 8
            why.append(f"label {cat_hit[0][0]}")

    if ev.runouts and d["runouts"]:
        pts, matched, differs = _runout_points(ev.runouts, d, common_tokens)
        score += pts
        if matched:
            why.append(f"runout matches ({matched}/{len(ev.runouts)} read)")
        if differs:
            why.append(f"runout differs: {differs}")

    a, t = _sim(ev.artist, d["artist"]), _sim(ev.title, d["title"])
    score += 15 * a + 15 * t
    if a > 0.85 and t > 0.85:
        why.append("artist & title match")
    elif t > 0.85:
        why.append("title matches")

    if ev.tracks and d["tracks"]:
        hits = sum(1 for tr in ev.tracks if any(_sim(tr, x) > 0.85 for x in d["tracks"]))
        score += 10 * hits / len(ev.tracks)
        if hits:
            why.append(f"{hits}/{len(ev.tracks)} tracks match")

    if ev.disc_count and d["vinyl_discs"]:
        if ev.disc_count == d["vinyl_discs"]:
            score += 5
        else:
            score -= 10
            why.append(f"{d['vinyl_discs']} disc(s), photos suggest {ev.disc_count}")

    if ev.mono_stereo and d["mono_stereo"]:
        if ev.mono_stereo == d["mono_stereo"]:
            score += 8
            why.append(d["mono_stereo"])
        else:
            score -= 15
            why.append(f"{d['mono_stereo']}, photos say {ev.mono_stereo}")

    if ev.descriptors and d["detail_terms"]:
        ev_terms = _terms(" ".join(ev.descriptors)) - common_details
        hits = sorted(ev_terms & d["detail_terms"])
        if hits:
            score += min(15, 4 * len(hits))
            why.append("details match: " + ", ".join(w.lower() for w in hits[:6]))

    if ev.year and d["year"] == ev.year:
        score += 3
        why.append(f"year {ev.year}")
    if ev.country and d["country"] and _sim(ev.country, d["country"]) > 0.8:
        score += 3
        why.append(d["country"])
    if not d["is_vinyl"]:
        score -= 20
        why.append("not a vinyl release")
    return score, why


TOP_GROUP_MARGIN = 15


def match(
    con: sqlite3.Connection, ev: Evidence, *, limit: int = 30, retrieve_limit: int = 200
) -> list[Candidate]:
    loaded = [d for d in (_load(con, rid) for rid in _retrieve(con, ev, retrieve_limit)) if d]

    # Pass 1: score on the basics (catno, label, title, mono/stereo...) to find the
    # contenders. Pass 2 scores runouts and pressing details only on what differs
    # *among the contenders* — the ~200 retrieved records include unrelated
    # releases, and against those nearly every word looks distinctive (on real
    # data, "deep groove" scored for every Kind of Blue pressing).
    basic = replace(ev, runouts=[], descriptors=[])
    base = {d["id"]: _score(basic, d)[0] for d in loaded}
    best = max(base.values(), default=0)
    group = [d for d in loaded if base[d["id"]] >= best - TOP_GROUP_MARGIN]
    common = _common_runout_tokens(group)
    detail_sets = [d["detail_terms"] for d in group if d["detail_terms"]]
    common_details = set.intersection(*detail_sets) if len(detail_sets) >= 2 else set()

    out = []
    for d in loaded:
        rid = d["id"]
        s, why = _score(ev, d, common, common_details)
        first = d["labels"][0] if d["labels"] else (None, None, None)
        out.append(
            Candidate(
                rid,
                round(s, 1),
                why,
                {
                    "id": rid,
                    "title": d["title"],
                    "artist": d["artist"],
                    "year": d["year"],
                    "country": d["country"],
                    "format_summary": d["format_summary"],
                    "label": first[0],
                    "catno": first[1],
                    "master_id": d["master_id"],
                    "runouts": [{"side": desc, "value": v} for desc, v in d["runouts"]],
                },
            )
        )
    # ties (common among pressings) list earliest first; unknown years last
    out.sort(key=lambda c: (-c.score, c.summary["year"] or 9999, c.release_id))
    return out[:limit]


def assess(cands: list[Candidate]) -> dict:
    """Is the top candidate a clear winner? Pressings of one album often tie on
    everything but runouts, which is exactly when to ask the user to check them."""
    if not cands:
        return {"verdict": "none"}
    top = cands[0]
    if len(cands) == 1 or top.score - cands[1].score >= 15:
        return {"verdict": "confident" if top.score >= 45 else "weak", "release_id": top.release_id}
    close = [c for c in cands if top.score - c.score < 15]
    same_master = top.summary["master_id"] and all(
        c.summary["master_id"] == top.summary["master_id"] for c in close
    )
    return {
        "verdict": "pressing" if same_master else "ambiguous",
        "release_ids": [c.release_id for c in close],
    }
