"""Matching runouts that were typed (or read) with mistakes.

People copying dead-wax etchings swap look-alike characters (0/O, 1/I/L, 5/S, 8/B),
drop or transpose a character, put the parts in a different order, or leave things
out. Discogs entries are just as uneven: many record only the base matrix number
('YEX 749') with no lacquer suffix or stamps. So:

- tokens are compared fuzzily (`tok_sim`): look-alikes fold together, one edit (two
  for long tokens) is tolerated, a prefix is a partial read; symbols match exactly;
- a reading is compared to a Discogs runout as a bag of tokens, order ignored, or as
  one compact string, whichever agrees better (`reading_sim`);
- each side is scored on its own: a reading for side B is compared with side B's
  runouts when Discogs says which side is which (`side_of`);
- a token the candidate *contradicts* (it records a different suffix) is not the same
  as one it says nothing about (it records only the base matrix): the second keeps
  some credit, so sparse entries don't tie with wrong ones (`candidate_points`).
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from difflib import SequenceMatcher

from vinyl.discogs import normalize as N

SIDES = "ABCDEF"

_SIDE_PATTERNS = [
    re.compile(r"\bSIDE\s*([A-F1-6])\b"),
    re.compile(r"\b([A-F1-6])\s*-?\s*SIDE\b"),
    re.compile(r"\b(?:RUNOUT|MATRIX|LABEL)\s*([A-F])\b"),
    re.compile(r"^\s*([A-F])\s*$"),
]


def side_of(description: str | None) -> str | None:
    """'Side A runout etching' / 'Runout side B (stamped)' / 'Side 2' / 'A-side' -> 'A', 'B'...
    None when the entry doesn't say."""
    text = N.fold(description or "")
    for pat in _SIDE_PATTERNS:
        m = pat.search(text)
        if m:
            c = m.group(1)
            return SIDES[int(c) - 1] if c.isdigit() else c
    return None


def tokens(text: str) -> list[str]:
    return [t for t in N.runout_tokens(text.replace("?", " ")) if t != "?"]


def _osa(a: str, b: str) -> int:
    """Edit distance counting an adjacent swap as one edit (optimal string alignment)."""
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def tok_sim(a: str, b: str) -> float:
    """How well two runout tokens agree, 0..1. Short tokens (lacquer suffixes like
    '1' vs '2') must match exactly or as a prefix: one edit there is a different
    pressing, not a typo."""
    if a == b:
        return 1.0
    if not (a.isalnum() and b.isalnum()):
        return 0.0  # symbols: △ is not ▽
    fa, fb = N.runout_fuzzy(a), N.runout_fuzzy(b)
    if fa == fb:
        return 0.95
    short, long_ = sorted((len(fa), len(fb)))
    if short >= 2 and (fa.startswith(fb) or fb.startswith(fa)):
        return 0.85  # partial read: 'PIT' ~ 'PITMAN', '3135' ~ '31350'
    if short < 3:
        return 0.0
    d = _osa(fa, fb)
    return 1 - d / long_ if d <= (1 if long_ < 7 else 2) else 0.0


def _compact(text: str) -> str:
    return N.runout_fuzzy(N.runout_key(text.replace("?", "")) or "")


def reading_sim(read: str, known: str) -> float:
    """A reading against one Discogs runout string, 0..1: order-independent token
    agreement, or compact-string agreement when tokens were split or run together
    ('YEX749' vs 'YEX 749')."""
    r, k = tokens(read), tokens(known)
    if not r or not k:
        return 0.0
    weights = [min(len(t), 6) if t.isalnum() else 2 for t in r]
    tok = sum(w * max(tok_sim(t, x) for x in k) for t, w in zip(r, weights)) / sum(weights)
    rc, kc = _compact(read), _compact(known)
    if not rc or not kc:
        comp = 0.0
    elif rc == kc:
        comp = 1.0
    elif len(rc) >= 5 and (rc in kc or kc in rc):
        comp = 0.9
    else:
        comp = SequenceMatcher(None, rc, kc).ratio() * 0.95
    return max(tok, comp)


def _pool(side: str | None, runouts: list[tuple[str | None, str]]) -> tuple[list[str], float]:
    """The candidate's runout strings a reading for `side` should be compared with,
    and a factor < 1 when only other sides' strings are left (the side may be mislabeled)."""
    labeled = [(side_of(d), v) for d, v in runouts]
    if side is None:
        return [v for _, v in labeled], 1.0
    near = [v for s, v in labeled if s in (side, None)]
    return (near, 1.0) if near else ([v for _, v in labeled], 0.8)


def common_tokens(runout_lists: list[list[tuple[str | None, str]]]) -> set[str]:
    """Tokens in every candidate's runouts — usually the catalog-number part of the
    matrix, which says nothing about *which* pressing it is."""
    sets = [{t for _, v in r for t in tokens(v)} for r in runout_lists if r]
    if len(sets) < 2:
        return set()
    return set.intersection(*sets)


SPARSE_CREDIT = 0.4  # the entry records nothing here: neither confirms nor contradicts


def candidate_points(
    readings: list[tuple[str | None, str]],
    runouts: list[tuple[str | None, str]],
    common: set[str],
) -> tuple[float, int, str]:
    """Score (side, text) readings against one candidate's (description, value) runouts,
    mostly on the tokens that differ between candidates. Returns (points up to 30,
    readings that matched, a token the candidate contradicts, for display)."""
    total, matched, differs = 0.0, 0, ""
    for side, text in readings:
        pool, factor = _pool(side, runouts)
        sim = max(reading_sim(text, v) for v in pool) * factor
        cand = {t for v in pool for t in tokens(v)}
        sparse = all(any(tok_sim(t, c) >= 0.85 for c in common) for t in cand)
        distinct = [t for t in tokens(text) if not any(tok_sim(t, c) >= 0.85 for c in common)]
        if distinct:
            credits = []
            for t in distinct:
                best = max((tok_sim(t, c) for c in cand), default=0.0)
                if best >= 0.75:
                    credits.append(best)
                elif sparse:
                    credits.append(SPARSE_CREDIT)
                else:
                    credits.append(0.0)
                    differs = differs or t
            frac = sum(credits) / len(credits) * factor
        else:
            frac = sim  # nothing distinctive was read; fall back to overall similarity
        total += 8 * sim + 22 * frac
        matched += frac >= 0.75
    return total / len(readings), matched, differs


# -- retrieval with typos ---------------------------------------------------------

_LOOKALIKE_GROUPS = ["0OQ", "1IL", "5S", "8B", "2Z", "6G"]
_LOOKALIKES = {c: g for g in _LOOKALIKE_GROUPS for c in g}


def prefix_variants(prefix: str, cap: int = 48) -> list[str]:
    """Other spellings of a typed matrix-number prefix, for finding the record when
    the first characters were mistyped, likeliest first: one look-alike swapped, then
    adjacent transpositions and single dropped characters, then two look-alikes. The
    exact prefix is not included."""
    spots = [(i, [a for a in _LOOKALIKES.get(c, "") if a != c]) for i, c in enumerate(prefix)]
    spots = [(i, alts) for i, alts in spots if alts]

    def swap(pairs: tuple) -> str:
        chars = list(prefix)
        for i, a in pairs:
            chars[i] = a
        return "".join(chars)

    out = [swap(((i, a),)) for i, alts in spots for a in alts]
    out += [prefix[:i] + prefix[i + 1] + prefix[i] + prefix[i + 2 :] for i in range(len(prefix) - 1)]
    if len(prefix) >= 7:
        out += [prefix[:i] + prefix[i + 1 :] for i in range(len(prefix))]
    for (i, ai), (j, aj) in itertools.combinations(spots, 2):
        out += [swap(((i, a), (j, b))) for a in ai for b in aj]
    return [v for v in dict.fromkeys(out) if v != prefix][:cap]


# -- suggestions while typing ----------------------------------------------------------


def suggest(
    known: list[tuple[int, str | None, str]], side: str | None, text: str, n: int = 4
) -> list[dict]:
    """The Discogs runout strings closest to what's being typed, among `known`
    (release_id, description, value) for the album in hand. Identical strings are
    one suggestion with the number of pressings that list it; ones that carry on from
    what's typed come first, and one that says no more than what's typed isn't shown."""
    typed = _compact(text)
    if len(typed) < 2:
        return []
    groups: dict[str, dict] = defaultdict(lambda: {"releases": set(), "score": 0.0, "values": {}})
    for rid, desc, value in known:
        key = N.runout_key(value)
        if not key:
            continue
        if N.runout_fuzzy(key) == typed:
            continue  # what's typed already says this
        s = side_of(desc)
        score = reading_sim(text, value)
        if N.runout_fuzzy(key).startswith(typed):
            score = max(score, 0.97)  # carries on from what's typed: the likeliest completion
        score *= 1.0 if side is None or s in (side, None) else 0.85
        g = groups[key]
        g["releases"].add(rid)
        g["score"] = max(g["score"], score)
        g["values"][value] = g["values"].get(value, 0) + 1
        if s:
            g["side"] = s
    out = [
        {
            "value": max(g["values"], key=g["values"].get),
            "side": g.get("side"),
            "pressings": len(g["releases"]),
            "score": round(g["score"], 3),
        }
        for g in groups.values()
        if g["score"] >= 0.45
    ]
    out.sort(key=lambda s: (-s["score"], -s["pressings"], s["value"]))
    return out[:n]
