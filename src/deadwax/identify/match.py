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

from deadwax.discogs import normalize as N
from deadwax.discogs import signatures as SIG

from . import marks as M
from . import pressings
from . import runouts as R


@dataclass
class Evidence:
    """Everything known about the record in hand, from any source."""

    barcodes: list[str] = field(default_factory=list)
    catnos: list[str] = field(default_factory=list)
    label_names: list[str] = field(default_factory=list)
    artist: str | None = None
    title: str | None = None
    # (side, text): side 'A'..'F' when known. Plain strings are accepted (side unknown).
    runouts: list = field(default_factory=list)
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
            runouts=[
                (_side(m.get("side")), m["text"]) for m in d.get("matrix") or [] if m.get("text")
            ],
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

    def __post_init__(self) -> None:
        self.runouts = [(None, r) if isinstance(r, str) else (r[0], r[1]) for r in self.runouts]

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


def _side(value: str | None) -> str | None:
    """A side as written ('A', 'Side B', '2') -> 'A'..'F'."""
    v = (value or "").strip().upper()
    if len(v) == 1 and v in R.SIDES:
        return v
    if v.isdigit() and 1 <= int(v) <= 6:
        return R.SIDES[int(v) - 1]
    return R.side_of(v)


# -- retrieval ---------------------------------------------------------------


def _runout_prefix(reading: str) -> str | None:
    """The matrix-number part of a runout, as a key prefix: alphanumeric tokens until
    there's a digit and enough characters to be selective ('AL 31350-1A △ STERLING'
    -> 'AL31350', 'BRK-1-6982 LW3' -> 'BRK16982'). Too short -> None."""
    out = ""
    for tok in R.tokens(reading)[:4]:
        if not tok.isalnum():
            continue
        out += tok
        if len(out) >= 6 and any(c.isdigit() for c in out):
            return out
    return out if len(out) >= 5 and any(c.isdigit() for c in out) else None


def _key(toks: list[str]) -> str | None:
    """Concatenated tokens as a retrieval prefix, if selective enough (a digit, 5+ chars)."""
    out = "".join(toks)
    return out if len(out) >= 5 and any(c.isdigit() for c in out) else None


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

    def by_prefix(prefix: str, n: int) -> set[int]:
        return {
            r[0]
            for r in con.execute(
                "SELECT release_id FROM release_identifiers WHERE type='Matrix / Runout' "
                "AND value_key >= ? AND value_key < ? LIMIT ?",
                (prefix, prefix + "~", n),
            )
        }

    for _, text in ev.runouts:
        # Typed (or read) runouts alone can find the record: Discogs runout keys start
        # with the matrix number, so an index range on a prefix finds them. Longest
        # prefix first (a short one like 'YEX750' matches every pressing of the album,
        # past any limit); then the first part plus the long number wherever it was
        # typed; then look-alike / transposed spellings of the prefix.
        toks = [t for t in R.tokens(text) if t.isalnum()]
        tries = [_key(toks[:k]) for k in range(min(len(toks), 4), 0, -1)]
        tries += [toks[0] + t for t in toks[1:] if sum(c.isdigit() for c in t) >= 3]
        found: set[int] = set()
        for prefix in dict.fromkeys(p for p in tries if p):
            found |= by_prefix(prefix, 300)
            if len(found) >= 3:
                break
        base = _runout_prefix(text)
        if len(found) < 3 and base:
            for variant in R.prefix_variants(base):
                found |= by_prefix(variant, 60)
        ids.update(found)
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
    company_rows = con.execute(
        "SELECT company_id, name, entity_type_name FROM release_companies WHERE release_id=?",
        (rid,),
    ).fetchall()
    companies = [f"{n} {role or ''}" for _, n, role in company_rows]
    d["credits"] = [
        M.Credit("company", cid, n, role)
        for cid, n, role in company_rows
        if cid and role in SIG.COMPANY_ROLES
    ] + _engineers(con, rid)
    d["label_colour"] = pressings.label_colour(notes)
    d["detail_terms"] = _terms(
        " ".join([notes, *other_ids, *companies, *(f"{a or ''} {b or ''}" for a, b in formats)])
    )
    return d


def _engineers(con: sqlite3.Connection, rid: int) -> list[M.Credit]:
    """Who cut / mastered it (the serving copy keeps only these credits; a serving copy
    made before it kept them has none)."""
    try:
        rows = con.execute(
            "SELECT artist_id, name, role FROM release_extraartists "
            f"WHERE release_id=? AND {SIG.engineer_role_sql()}",
            (rid,),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [
        M.Credit("engineer", aid, n, SIG.role_of(role or "", SIG.ENGINEER_ROLES))
        for aid, n, role in rows
        if aid
    ]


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


def _score(
    ev: Evidence,
    d: dict,
    common_tokens: set[str] = frozenset(),
    common_details: set[str] = frozenset(),
    typed_marks: dict[str, list[M.Mark]] | None = None,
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
        pts, matched, differs = R.candidate_points(ev.runouts, d["runouts"], common_tokens)
        score += pts
        if matched:
            why.append(f"runout matches ({matched}/{len(ev.runouts)} read)")
        if differs:
            why.append(f"runout differs: {differs}")
    if typed_marks:
        # marks the candidate's runouts don't show, through its credits and era
        own = {t for _, v in d["runouts"] for t in R.tokens(v)}
        pts, mark_why = M.credit_points(typed_marks, d["credits"], own, d["year"])
        score += pts
        why += mark_why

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
    common = R.common_tokens([d["runouts"] for d in group])
    detail_sets = [d["detail_terms"] for d in group if d["detail_terms"]]
    common_details = set.intersection(*detail_sets) if len(detail_sets) >= 2 else set()
    found = M.lookup(con, {t for _, text in ev.runouts for t in R.tokens(text)})
    typed_marks = M.mark_tokens(ev.runouts, found)
    sigs = M.signatures_of(con, {(c.kind, c.ref_id) for d in loaded for c in d["credits"]})

    out = []
    for d in loaded:
        rid = d["id"]
        s, why = _score(ev, d, common, common_details, typed_marks)
        first = d["labels"][0] if d["labels"] else (None, None, None)
        # the catalog number the reading matched (a release can list several: the Dutch
        # Late For The Sky lists AS 43 007 and 7E-1017; Warner writes '9 60457-1-E' and
        # '60457-1-E'): editions are keyed on it (levels.edition_key)
        read = {N.catno_key(c) for c in ev.catnos} - {None}
        hit = next((lab for lab in d["labels"] if lab[2] and lab[2] in read), first)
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
                    "edition_label": hit[0],
                    "edition_catno": hit[1],
                    "master_id": d["master_id"],
                    "label_colour": d["label_colour"],
                    "runouts": [{"side": desc, "value": v} for desc, v in d["runouts"]],
                    # credited engineers / studios / plants with their learned marks,
                    # for questions ("which of these plant marks is in the runout?")
                    "marks": _credited_marks(d["credits"], sigs),
                },
            )
        )
    # ties (common among pressings) list earliest first; unknown years last
    out.sort(key=lambda c: (-c.score, c.summary["year"] or 9999, c.release_id))
    return out[:limit]


def _credited_marks(credits: list[M.Credit], sigs: dict) -> list[dict]:
    out: dict[tuple[str, str], dict] = {}
    for c in credits:
        if c.credit not in M.DECISIVE:
            continue  # "Manufactured By" Columbia Records is the label company, not a plant
        toks = sigs.get((c.kind, c.ref_id))
        if toks:
            out.setdefault((c.role, c.name), {"role": c.role, "name": c.name, "tokens": toks})
    return list(out.values())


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


# What each kind of evidence is called when explaining how the field was narrowed.
_FACTORS = (
    ("barcodes", "barcode"),
    ("catnos", "catalog number"),
    ("label_names", "label"),
    ("runouts", "runout"),
    ("mono_stereo", "mono/stereo"),
    ("descriptors", "label design & printed details"),
    ("tracks", "tracks"),
    ("disc_count", "number of discs"),
)


def funnel(con: sqlite3.Connection, ev: Evidence, cands: list[Candidate], assessment: dict) -> dict:
    """How many pressings this could have been, and what narrowed it down:
    'best 3 of 34 pressings of this album; 12 share catalog number PCS 7088'.

    Counts vinyl releases only. `album` is the top candidate's master (all its
    pressings); `catno` how many of those carry a catalog number that was read;
    `contenders` how many are still close after everything was compared."""
    if not cands:
        return {}
    top = cands[0].summary
    out: dict = {
        "shown": len(cands),
        "contenders": len(assessment.get("release_ids") or [top["id"]]),
        "factors": [name for attr, name in _FACTORS if getattr(ev, attr)],
    }
    master = top.get("master_id")
    if master:
        out["album"] = con.execute(
            "SELECT count(*) FROM releases WHERE master_id=? AND is_vinyl=1", (master,)
        ).fetchone()[0]
    keys = sorted({N.catno_key(c) for c in ev.catnos} - {None})
    if keys:
        marks = ",".join("?" * len(keys))
        sql = (
            "SELECT count(DISTINCT l.release_id) FROM release_labels l "
            f"JOIN releases r ON r.id = l.release_id WHERE l.catno_key IN ({marks}) AND r.is_vinyl=1"
        )
        args: list = list(keys)
        if master:
            sql += " AND r.master_id=?"
            args.append(master)
        out["catno"] = con.execute(sql, args).fetchone()[0]
        printed = next((c for c in ev.catnos if N.catno_key(c) in keys), keys[0])
        out["catno_text"] = printed
    return out
