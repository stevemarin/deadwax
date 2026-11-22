"""Known runout marks: which engineer, mastering house or plant a runout token points to.

Reads the signature tables the build learns from the dump (`discogs/signatures.py`):
'RL' -> Bob Ludwig (lacquer cut, 1974–2018), 'T1' -> Columbia's Terre Haute plant. A DB
built before those tables existed simply has no marks.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

PLANT_CREDITS = {"Pressed By", "Manufactured By", "Plated By"}
STUDIO_CREDITS = {"Lacquer Cut At", "Mastered At", "Remastered At"}

# A runout token is only taken as someone's mark when it's far more common on their
# releases than on vinyl overall: suffixes like 'A1' / 'B1' clear the build's ×8 cut for
# some plants (they use them on everything) but aren't marks.
MIN_LIFT = 20.0


@dataclass(frozen=True)
class Mark:
    token: str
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
            f"""SELECT k.token, m.name, m.kind, m.role, k.share, m.with_runouts, m.releases,
                       m.year_lo, m.year_hi
                FROM runout_mark_tokens k JOIN runout_marks m ON m.id = k.mark_id
                WHERE k.token IN ({",".join("?" * len(wanted))})
                  AND (k.source = 'anv' OR k.lift >= ?)""",
            (*wanted, MIN_LIFT),
        ).fetchall()
    except sqlite3.OperationalError:  # built before signatures existed
        return {}
    best: dict[tuple[str, str], Mark] = {}
    for tok, name, kind, credit, share, with_r, n, lo, hi in rows:
        m = Mark(tok, name, _role(kind, credit), credit, share, with_r or n, lo, hi)
        if (tok, name) not in best or m.weight > best[tok, name].weight:
            best[tok, name] = m  # one per mark: the runout row or the ANV, whichever is stronger
    out: dict[str, list[Mark]] = {}
    for m in best.values():
        out.setdefault(m.token, []).append(m)
    return {t: sorted(ms, key=lambda m: -m.weight) for t, ms in out.items()}
