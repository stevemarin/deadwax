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
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from deadwax.discogs import normalize as N

if TYPE_CHECKING:
    from .marks import Mark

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


def _code_letter_changed(a: str, b: str) -> bool:
    """Tokens mixing letters and digits that differ in one letter of a 1–2 letter run:
    '5129A'/'5129B' (side), '01A1'/'01B1' (side), '681459CP'/'681459CT' (Pitman vs Terre
    Haute). That's a different code, not a typo; on the dump these one-letter
    differences are almost all side, lacquer or plant letters."""
    if len(a) != len(b) or a.isalpha() or a.isdigit():
        return False
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    if len(diff) != 1 or not (a[diff[0]].isalpha() and b[diff[0]].isalpha()):
        return False
    lo = hi = diff[0]
    while lo > 0 and a[lo - 1].isalpha():
        lo -= 1
    while hi < len(a) - 1 and a[hi + 1].isalpha():
        hi += 1
    return hi - lo + 1 <= 2


def tok_sim(a: str, b: str) -> float:
    """How well two runout tokens agree, 0..1. Short tokens (lacquer suffixes like
    '1' vs '2') must match exactly or as a prefix: one edit there is a different
    pressing, not a typo. So must a code letter inside a longer token ('5129A' vs
    '5129B'), unless the two are look-alikes."""
    if a == b:
        return 1.0
    if not (a.isalnum() and b.isalnum()):
        return 0.0  # symbols: △ is not ▽
    fa, fb = N.runout_fuzzy(a), N.runout_fuzzy(b)
    if fa == fb:
        return 0.95
    if _code_letter_changed(a, b):
        return 0.0
    short, long_ = sorted((len(fa), len(fb)))
    if short >= 2 and (fa.startswith(fb) or fb.startswith(fa)):
        return 0.85  # partial read: 'PIT' ~ 'PITMAN', '3135' ~ '31350'
    if short < 3:
        return 0.0
    d = _osa(fa, fb)
    return 1 - d / long_ if d <= (1 if long_ < 7 else 2) else 0.0


def _compact(text: str) -> str:
    return N.runout_fuzzy(N.runout_key(text.replace("?", "")) or "")


def _number_at(toks: list[str]) -> int | None:
    """Index of the matrix number: the first token with 3+ digits."""
    return next((i for i, t in enumerate(toks) if sum(c.isdigit() for c in t) >= 3), None)


_NOT_PREFIX = {"SIDE", "RUNOUT", "MATRIX", "LABEL"}
_DIGIT_LIKE = set("OQILSBZG")


def _prefix_at(toks: list[str]) -> tuple[int | None, str]:
    """(index of the prefix token or None, the prefix): the letters a matrix number starts
    with, run together ('AL31350' -> 'AL') or the letters token just before it ('YEX 749',
    'ST-A-12345' -> 'A'). They say mono or stereo (XEX/YEX), which side (AL/BL) or which
    series, so two different prefixes are different matrices."""
    num = _number_at(toks)
    if num is None:
        return None, ""
    lead = re.match(r"[A-Z]+", toks[num])
    # 'S5297' / 'O42207': letters that all look like digits, then digits, are a misread
    # number, not a prefix
    if lead and not (set(lead.group()) <= _DIGIT_LIKE and toks[num][lead.end() :].isdigit()):
        return None, lead.group()
    after_label = num > 1 and toks[num - 2] in _NOT_PREFIX  # 'Side A 31350': A is the side
    if num > 0 and toks[num - 1].isalpha() and toks[num - 1] not in _NOT_PREFIX and not after_label:
        return num - 1, toks[num - 1]
    return None, ""


def matrix_prefix(text: str) -> str:
    """The matrix number's letter prefix ('' when there isn't one), see `_prefix_at`."""
    return _prefix_at(tokens(text))[1]


def prefixes_conflict(a: str, b: str) -> bool:
    """Two readings whose matrix prefixes differ beyond look-alikes, partial reads and
    typos: 'YEX' vs 'XEX' (stereo / mono) and 'AL' vs 'BL' (sides) yes; 'AL' vs 'AI',
    'YEX' vs 'EX', 'AMLH' vs 'AMH' / 'MALH', or a missing prefix no. Prefixes of 3+ letters
    are words people mistype like any other; only their leading letter is structural
    (EMI's XEX/YEX), as on the dump."""
    if not a or not b:
        return False
    fa, fb = N.runout_fuzzy(a, short_codes=False), N.runout_fuzzy(b, short_codes=False)
    if fa.startswith(fb) or fb.startswith(fa) or fa.endswith(fb) or fb.endswith(fa):
        return False
    if min(len(fa), len(fb)) >= 3:
        return len(fa) == len(fb) and fa[1:] == fb[1:]
    return True


def reading_sim(read: str, known: str) -> float:
    """A reading against one Discogs runout string, 0..1: order-independent token
    agreement, or compact-string agreement when tokens were split or run together
    ('YEX749' vs 'YEX 749'). Different matrix prefixes ('YEX 749' vs 'XEX 749', stereo
    vs mono; 'AL' vs 'BL', side 1 vs 2) are different matrices: at most 0.5."""
    r, k = tokens(read), tokens(known)
    if not r or not k:
        return 0.0
    (r_at, r_pre), (_, k_pre) = _prefix_at(r), _prefix_at(k)
    conflict = prefixes_conflict(r_pre, k_pre)
    weights = [min(len(t), 6) if t.isalnum() else 2 for t in r]
    sims = [
        0.0 if conflict and i == r_at else max(tok_sim(t, x) for x in k) for i, t in enumerate(r)
    ]
    tok = sum(w * s for s, w in zip(sims, weights)) / sum(weights)
    rc, kc = _compact(read), _compact(known)
    if conflict:
        return min(tok, 0.5)  # another matrix (side, mono/stereo) that shares the number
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


def _joined(toks: list[str]) -> set[str]:
    """A matrix prefix split in two, run together: 'ST', 'A' before '743267' -> 'STA'.
    People and Discogs split the same prefix differently ('ST-A-743267' vs 'STA 743267';
    on real label photos small print loses its hyphens). Only letters right before a
    plain number: joining codes ('1', '1' -> '11') or words ('PRIME', 'CUT') made
    unrelated pressings agree (measured on real albums)."""
    return {toks[i] + toks[i + 1] for i in range(len(toks) - 2) if _joinable(toks, i)}


def _joinable(toks: list[str], i: int) -> bool:
    a, b, after = toks[i], toks[i + 1], toks[i + 2]
    short = 3 >= len(a) and 3 >= len(b) and len(a + b) >= 3  # prefix pieces: ST, A, CS
    return a.isalpha() and b.isalpha() and short and after.isdigit() and len(after) >= 3


def _merge(toks: list[str], cand: set[str]) -> list[str]:
    """The reading's tokens with a split matrix prefix run together where the candidate
    writes it as one token ('ST', 'A' against 'STA')."""
    folded = {N.runout_fuzzy(c) for c in cand}
    out: list[str] = []
    i = 0
    while i < len(toks):
        pair = toks[i] + toks[i + 1] if i + 2 < len(toks) and _joinable(toks, i) else ""
        if pair and (pair in cand or N.runout_fuzzy(pair) in folded):
            out.append(pair)
            i += 2
        else:
            out.append(toks[i])
            i += 1
    return out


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
        raw = {t for v in pool for t in tokens(v)}
        cand = raw | {j for v in pool for j in _joined(tokens(v))}
        sparse = all(any(tok_sim(t, c) >= 0.85 for c in common) for t in raw)
        read = _merge(tokens(text), cand)
        distinct = [t for t in read if not any(tok_sim(t, c) >= 0.85 for c in common)]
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
    out += [
        prefix[:i] + prefix[i + 1] + prefix[i] + prefix[i + 2 :] for i in range(len(prefix) - 1)
    ]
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


# -- roles ---------------------------------------------------------------------------

ROLES = ("matrix", "suffix", "engineer", "studio", "plant", "symbol", "word", "code")


def _short_code(t: str) -> bool:
    """A lacquer / stamper / side code: '1', '2C', '1A', 'A1', 'B'."""
    return len(t) <= 3 and t.isalnum() and (any(c.isdigit() for c in t) or len(t) == 1)


def _suffix_shape(t: str) -> bool:
    """Digits and side letters only ('1A', '2', 'B', 'A1'): how lacquer / side suffixes
    look. 'T1', 'P', 'S1' don't, so after the number those are plant marks if known."""
    return all(c.isdigit() or c in SIDES for c in t)


def roles(text: str, marks: Mapping[str, Sequence[Mark]] | None = None) -> list[tuple[str, str]]:
    """(token, role) for one runout string. A runout isn't a bag of tokens: there's the
    matrix number with its letter prefix ('YEX 749'), the lacquer / side suffixes right
    after it ('-2', '1A'), and marks anywhere: an engineer's ('RL', 'KPG'), a mastering
    house's (STERLING), a plant's ('T1', 'MR'). `marks` (from `marks.lookup`) says which
    tokens are someone's mark; without it they're 'word' / 'code'. Right after the matrix
    number, a short code shaped like a suffix ('1A', '2', 'A1') is the suffix even if
    some plant also writes it; one that isn't ('T1', 'P') is a mark when it's known."""
    marks = marks or {}
    toks = tokens(text)
    num = _number_at(toks)
    pre_at, _ = _prefix_at(toks)
    out: list[tuple[str, str]] = []
    in_suffix = num is not None
    for i, t in enumerate(toks):
        if i == num or i == pre_at:
            role = "matrix"
        elif in_suffix and _short_code(t) and (t not in marks or _suffix_shape(t)):
            role = "suffix"  # '1A' after the number, even if some plant also writes 1A
        elif t in marks:
            role = marks[t][0].role
        elif not t.isalnum():
            role = "symbol"
        elif t.isalpha():
            role = "word"
        else:
            role = "code"
        if num is not None and i > num and role != "suffix":
            in_suffix = False
        out.append((t, role))
    return out
