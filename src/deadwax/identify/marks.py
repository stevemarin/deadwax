"""Known runout marks: which engineer, mastering house or plant a runout token points to,
and what a candidate's credits say about them.

Reads the signature tables the build learns from the dump (`discogs/signatures.py`):
'RL' -> Bob Ludwig (lacquer cut, 1974–2018), 'T1' -> Columbia's Terre Haute plant. A DB
built before those tables existed simply has no marks.

Many Discogs entries record who cut and pressed a record but not the runout marks that
say so (or only the base matrix). `credit_points` lets a typed mark count through the
credits: 'RL' typed, an entry with no RL in its runouts but "Lacquer Cut By Bob Ludwig"
gains; one crediting another cutter loses; one from 1959 loses a little (Kevin Gray's
KPG isn't on a 1959 original).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

PLANT_CREDITS = {"Pressed By", "Manufactured By", "Plated By"}
STUDIO_CREDITS = {"Lacquer Cut At", "Mastered At", "Remastered At"}

# A runout token is only taken as someone's mark when it's far more common on their
# releases than on vinyl overall: suffixes like 'A1' / 'B1' clear the build's ×8 cut for
# some plants (they use them on everything) but aren't marks.
MIN_LIFT = 20.0
SINGLE_MIN_SHARE = 0.3  # a one-character mark must be on this share of its releases ('P')


def _eligible(tok: str, source: str, share: float) -> bool:
    """Could this token be a mark at all? Measured on the dump (credits contradicting the
    release's own runouts): bare numbers ('4', '14'), suffix-shaped codes ('1A', 'B4') and
    one-letter credit spellings (Kees Grijpink's 'C') made false contradictions. A single
    character counts only as a strong runout mark: Pitman's P, RCA Indianapolis' I."""
    if tok.isdigit():
        return False
    if (
        len(tok) <= 3
        and any(c.isdigit() for c in tok)
        and all(c.isdigit() or c in "ABCDEF" for c in tok)
    ):
        return False
    if len(tok) == 1:
        return source == "runout" and share >= SINGLE_MIN_SHARE
    return True


@dataclass(frozen=True)
class Mark:
    token: str
    kind: str  # 'engineer' | 'company'
    ref_id: int  # Discogs artist / label (company) id
    name: str
    role: str  # 'engineer' | 'studio' | 'plant'
    credit: str  # 'Lacquer Cut By', 'Pressed By', ...
    share: float  # of its releases (with runouts) that carry the token
    releases: int  # its vinyl releases with runouts
    year_lo: int | None
    year_hi: int | None

    @property
    def weight(self) -> float:
        """How many releases carry it: ranks 'RL' as Bob Ludwig's (15k releases) over a
        small engineer's who also signs RL."""
        return self.share * self.releases


def _role(kind: str, credit: str) -> str:
    if kind == "engineer":
        return "engineer"
    return "plant" if credit in PLANT_CREDITS else "studio"


def lookup(con: sqlite3.Connection, toks: Iterable[str]) -> dict[str, list[Mark]]:
    """{token: its marks, likeliest first} for the tokens that are someone's mark."""
    wanted = sorted({t for t in toks if t})
    if not wanted:
        return {}
    try:
        rows = con.execute(
            f"""SELECT k.token, k.source, m.kind, m.ref_id, m.name, m.role, k.share,
                       m.with_runouts,
                       m.releases,
                       m.year_lo, m.year_hi
                FROM runout_mark_tokens k JOIN runout_marks m ON m.id = k.mark_id
                WHERE k.token IN ({",".join("?" * len(wanted))})
                  AND (k.source = 'anv' OR k.lift >= ?)""",
            (*wanted, MIN_LIFT),
        ).fetchall()
    except sqlite3.OperationalError:  # built before signatures existed
        return {}
    best: dict[tuple[str, str], Mark] = {}
    for tok, source, kind, ref, name, credit, share, with_r, n, lo, hi in rows:
        if not _eligible(tok, source, share):
            continue
        m = Mark(tok, kind, ref, name, _role(kind, credit), credit, share, with_r or n, lo, hi)
        if (tok, name) not in best or m.weight > best[tok, name].weight:
            best[tok, name] = m  # one per mark: the runout row or the ANV, whichever is stronger
    out: dict[str, list[Mark]] = {}
    for m in best.values():
        out.setdefault(m.token, []).append(m)
    return {t: sorted(ms, key=lambda m: -m.weight) for t, ms in out.items()}


# -- credits ---------------------------------------------------------------------------

# Points, kept below the runout part's 30: credits are second-hand evidence for a mark.
SUPPORT = 8.0  # the credits name the mark's engineer / studio / plant
CONTRADICT = {"plant": 8.0, "studio": 6.0, "engineer": 4.0}  # a record has one plant;
# engineers less sure: "Mastered By" one person, cut by another, only one credited
ERA = 5.0  # the candidate is from years the mark wasn't in use
ERA_MARGIN = 5  # years beyond the 10th–90th percentile span
STILL_ACTIVE = 10  # a span reaching within this many years of today has no end
DOMINANT = 0.8  # share of a token's weight its top mark needs to be "the" mark
# Only a well-attested mark can count *against* a candidate: on this share of its
# releases, with enough of them; small entities' quirks ('FUNK', 'ANGELES') can't.
FIRM_SHARE = 0.25
FIRM_RELEASES = 200
# Credits that say who actually cut / pressed it. "Manufactured By" often names the label
# company and "Plated By" the metalwork shop, so they support but don't contradict.
DECISIVE = {
    "Pressed By",
    "Lacquer Cut At",
    "Mastered At",
    "Lacquer Cut By",
    "Mastered By",
    "Remastered By",
}
CAP = 12.0


@dataclass(frozen=True)
class Credit:
    kind: str  # 'engineer' | 'company'
    ref_id: int
    name: str
    credit: str  # 'Lacquer Cut By', 'Pressed By', ...

    @property
    def role(self) -> str:
        return _role(self.kind, self.credit)


def mark_tokens(
    readings: list[tuple[str | None, str]], found: dict[str, list[Mark]]
) -> dict[str, list[Mark]]:
    """The typed tokens that are marks *in their position* (`runouts.roles`): a '1A' right
    after the matrix number is its suffix even if some plant also writes 1A."""
    from . import runouts as R

    out: dict[str, list[Mark]] = {}
    for _, text in readings:
        for tok, role in R.roles(text, found):
            if role in ("engineer", "studio", "plant"):
                out[tok] = found[tok]
    return out


def _era_end(year_hi: int) -> int:
    """A mark seen up to recent years is probably still in use (MPO on a 2026 record):
    no upper bound then."""
    return 9999 if year_hi >= date.today().year - STILL_ACTIVE else year_hi + ERA_MARGIN


def _dominant(ms: list[Mark]) -> bool:
    total = sum(m.weight for m in ms)
    return bool(total) and ms[0].weight / total >= DOMINANT


def credit_points(
    typed: dict[str, list[Mark]],
    credits: list[Credit],
    runout_tokens: set[str],
    year: int | None,
) -> tuple[float, list[str]]:
    """Points (±CAP) and reasons for one candidate from the typed marks (`mark_tokens`)
    its own runouts don't already show (those are scored as runouts)."""
    from . import runouts as R

    pts, why = 0.0, []
    credited = {(c.kind, c.ref_id) for c in credits}
    for tok, ms in typed.items():
        if any(R.tok_sim(tok, t) >= 0.85 for t in runout_tokens):
            continue
        hit = next((m for m in ms if (m.kind, m.ref_id) in credited), None)
        if hit:
            pts += SUPPORT
            why.append(f"{tok}: credits say {hit.credit.lower()} {hit.name}")
            continue
        top = ms[0]
        if (
            not _dominant(ms)
            or top.share < FIRM_SHARE
            or top.releases < FIRM_RELEASES
            or len(tok) == 1
        ):
            # 'S' is several engineers and a plant; weak marks, and single letters (RCA's
            # 'I' is also any stray I), only support
            continue
        others = [c for c in credits if c.role == top.role and c.credit in DECISIVE]
        if others:
            pts -= CONTRADICT[top.role]
            why.append(
                f"{tok} is {top.name}'s; credits say {others[0].credit.lower()} {others[0].name}"
            )
        elif (
            year
            and top.year_lo
            and top.year_hi
            and not top.year_lo - ERA_MARGIN <= year <= _era_end(top.year_hi)
        ):
            pts -= ERA
            why.append(f"{tok} ({top.name}) is on {top.year_lo}–{top.year_hi} records")
    return max(-CAP, min(CAP, pts)), why


def signatures_of(
    con: sqlite3.Connection, refs: Iterable[tuple[str, int]], n: int = 2
) -> dict[tuple[str, int], list[str]]:
    """{(kind, ref_id): its likeliest marks} for credited engineers / companies, to show
    as question options ('T' or 'T1' for Terre Haute). A second mark is shown only when it's
    at least half as common as the first (Pitman's 'ZSS', a singles prefix, isn't).
    Ones with no learned mark are left out."""
    refs = sorted(set(refs))
    if not refs:
        return {}
    out: dict[tuple[str, int], list[str]] = {}
    try:
        for i in range(0, len(refs), 400):
            chunk = refs[i : i + 400]
            where = " OR ".join("(m.kind = ? AND m.ref_id = ?)" for _ in chunk)
            rows = con.execute(
                f"""SELECT m.kind, m.ref_id, k.token, k.share FROM runout_marks m
                    JOIN runout_mark_tokens k ON k.mark_id = m.id
                    WHERE ({where}) AND k.source = 'runout' AND k.lift >= ?
                    ORDER BY k.share DESC""",
                (*(x for ref in chunk for x in ref), MIN_LIFT),
            ).fetchall()
            first: dict[tuple[str, int], float] = {}
            for kind, ref, tok, share in rows:
                if not _eligible(tok, "runout", share):
                    continue
                toks = out.setdefault((kind, ref), [])
                top = first.setdefault((kind, ref), share)
                if len(toks) < n and tok not in toks and share >= top / 2:
                    toks.append(tok)
    except sqlite3.OperationalError:  # built before signatures existed
        return {}
    return out
