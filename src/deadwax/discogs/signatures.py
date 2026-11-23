"""Runout signatures: which runout tokens mark which cutting engineer, mastering house
or pressing plant, learned from the dump itself.

Discogs credits the people and companies behind a pressing ("Lacquer Cut By",
"Pressed By", ...) and records its runouts, so the tokens that show up on an engineer's
or plant's releases far more often than on vinyl overall are their marks: Bob Ludwig's
'RL', Kevin Gray's 'KPG', Porky's 'PORKY PRIME CUT', Terre Haute's 'T1', Monarch's 'MR △'.
Editors also set the credit's ANV (name as written) to the signature itself, so ANVs
are recorded too. Each mark carries the years and genres it worked in, which bound the
era of a pressing that carries it (see docs/research-runouts-2026-11-21.md).

Built into the full DB at the end of `build` (or by `deadwax-data signatures`) and
copied into the serving DB by `thin`. The work runs in SQL temp tables so memory stays
bounded on the full ~50 GB DB; it reads runouts twice (members' tokens, then how common
the candidate tokens are across all vinyl).

    runout_marks        one row per engineer / company with enough vinyl releases
    runout_mark_tokens  tokens that mark it: source 'runout' (share, lift) or 'anv'
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter, defaultdict
from collections.abc import Callable

from . import normalize as N

TABLES = ("runout_marks", "runout_mark_tokens")

DDL = """
-- main. everywhere: thin.py runs this with the source DB attached
DROP TABLE IF EXISTS main.runout_marks;
DROP TABLE IF EXISTS main.runout_mark_tokens;
CREATE TABLE main.runout_marks (
    id           INTEGER PRIMARY KEY,
    kind         TEXT,     -- 'engineer' (artist id) | 'company' (label id)
    ref_id       INTEGER,
    name         TEXT,
    role         TEXT,     -- most common credit: 'Lacquer Cut By', 'Pressed By', ...
    releases     INTEGER,  -- vinyl releases credited
    with_runouts INTEGER,  -- ... of which record runouts
    year_lo      INTEGER,  -- 10th / 90th percentile release year: the active era
    year_hi      INTEGER,
    genres       TEXT      -- JSON [[genre, share], ...], top 4
);
CREATE TABLE main.runout_mark_tokens (
    mark_id  INTEGER,
    token    TEXT,     -- normalize.runout_tokens() form ('RL', 'T1', '△')
    source   TEXT,     -- 'runout': mined from runouts | 'anv': the credit as written
    share    REAL,     -- runout: of the mark's releases with runouts; anv: of its credits
    lift     REAL,     -- runout: share / share on all vinyl with runouts; anv: NULL
    releases INTEGER
);
CREATE UNIQUE INDEX main.ix_runout_marks_ref ON runout_marks(kind, ref_id);
CREATE INDEX main.ix_runout_mark_tokens ON runout_mark_tokens(token);
CREATE INDEX main.ix_runout_mark_tokens_mark ON runout_mark_tokens(mark_id);
"""

# Credit roles carry notes ('Lacquer Cut By [Uncredited]'), so they're matched as
# substrings; the first that matches names the role.
ENGINEER_ROLES = ("Lacquer Cut By", "Remastered By", "Mastered By")
COMPANY_ROLES = (
    "Lacquer Cut At",
    "Mastered At",
    "Remastered At",
    "Pressed By",
    "Manufactured By",
    "Plated By",
)

MIN_RELEASES = {"engineer": 25, "company": 100}
MIN_PAIR = 5  # a token on fewer of the mark's releases says nothing
MIN_SHARE = 0.08
MIN_LIFT = 8.0
MAX_TOKEN_LEN = 12  # longer ones are matrix numbers, not marks
MAX_TOKENS = 8  # per mark and source
MIN_ANV_SHARE = 0.05
MIN_ANV_COUNT = 3

RUNOUT = "Matrix / Runout"


def engineer_role_sql(col: str = "role") -> str:
    """WHERE clause selecting cutting / mastering credits (also used by thin.py)."""
    return "(" + " OR ".join(f"{col} LIKE '%{r}%'" for r in ENGINEER_ROLES) + ")"


def role_of(role: str, roles: tuple[str, ...]) -> str:
    return next((r for r in roles if r in role), role)


# Discogs entries annotate runouts ('[anvil symbol]', '# etched', '"IAM" logo'): the
# brackets, quotes and these words are the editor's, not the record's. Real symbols
# (△ ☆ @ ❀ ¢ ·) stay; so do words naming a mark ('ANVIL'), which editors type alike.
_ANNOTATION_CHARS = set("[](){}<>#\"'`:;*!?|\\")
_ANNOTATION_WORDS = {"SYMBOL", "LOGO", "ETCHED", "STAMPED", "STAMP", "ETCHING", "HANDETCHED"}


def _tokens(value: str | None) -> set[str]:
    return {
        t
        for t in N.runout_tokens(value or "")
        if t not in _ANNOTATION_CHARS and t not in _ANNOTATION_WORDS
    }


def _percentile(sorted_years: list[int], p: float) -> int:
    return sorted_years[min(len(sorted_years) - 1, int(p * len(sorted_years)))]


def _runouts_by_release(con: sqlite3.Connection, where: str):
    """(release_id, token set) per vinyl release with runouts, in release order."""
    cur = con.execute(
        f"""SELECT i.release_id, i.value FROM release_identifiers i
            JOIN releases r ON r.id = i.release_id AND r.is_vinyl = 1
            WHERE i.type = '{RUNOUT}' {where}
            ORDER BY i.release_id"""
    )
    rid: int | None = None
    toks: set[str] = set()
    for r, v in cur:
        if r != rid:
            if rid is not None:
                yield rid, toks
            rid, toks = r, set()
        toks |= _tokens(v)
    if rid is not None:
        yield rid, toks


def build(con: sqlite3.Connection, log: Callable[..., None] = print) -> dict[str, int]:
    """(Re)create the signature tables in `con` from its own credits, companies and
    runouts. Returns {'marks': n, 'tokens': n}."""
    t0 = time.time()
    con.executescript(DDL)
    con.executescript(
        """DROP TABLE IF EXISTS temp.sig_credit;
           DROP TABLE IF EXISTS temp.sig_member;
           DROP TABLE IF EXISTS temp.sig_tok;"""
    )

    # 1. Credits on vinyl releases, engineers and companies alike.
    con.execute(
        "CREATE TEMP TABLE sig_credit (kind TEXT, ref_id INT, name TEXT, role TEXT, "
        "anv TEXT, release_id INT)"
    )
    con.execute(
        f"""INSERT INTO sig_credit
            SELECT 'engineer', e.artist_id, e.name, e.role, e.anv, e.release_id
            FROM release_extraartists e JOIN releases r ON r.id = e.release_id AND r.is_vinyl = 1
            WHERE e.artist_id IS NOT NULL AND {engineer_role_sql("e.role")}"""
    )
    marks = ",".join(f"'{r}'" for r in COMPANY_ROLES)
    con.execute(
        f"""INSERT INTO sig_credit
            SELECT 'company', c.company_id, c.name, c.entity_type_name, NULL, c.release_id
            FROM release_companies c JOIN releases r ON r.id = c.release_id AND r.is_vinyl = 1
            WHERE c.company_id IS NOT NULL AND c.entity_type_name IN ({marks})"""
    )

    # 2. Marks with enough releases; their most common name and role.
    roles: dict[tuple[str, int], Counter[str]] = defaultdict(Counter)
    names: dict[tuple[str, int], Counter[str]] = defaultdict(Counter)
    for kind, ref, name, role, n in con.execute(
        "SELECT kind, ref_id, name, role, count(*) FROM sig_credit GROUP BY 1, 2, 3, 4"
    ):
        rs = ENGINEER_ROLES if kind == "engineer" else COMPANY_ROLES
        roles[kind, ref][role_of(role or "", rs)] += n
        names[kind, ref][name] += n
    counts = {
        (k, r): n
        for k, r, n in con.execute(
            "SELECT kind, ref_id, count(DISTINCT release_id) FROM sig_credit GROUP BY 1, 2"
        )
    }
    con.executemany(
        "INSERT INTO runout_marks(kind, ref_id, name, role, releases) VALUES (?, ?, ?, ?, ?)",
        (
            (k, r, names[k, r].most_common(1)[0][0], roles[k, r].most_common(1)[0][0], n)
            for (k, r), n in counts.items()
            if n >= MIN_RELEASES[k]
        ),
    )
    con.execute(
        """CREATE TEMP TABLE sig_member AS
           SELECT DISTINCT m.id AS mark_id, c.release_id
           FROM sig_credit c JOIN runout_marks m ON m.kind = c.kind AND m.ref_id = c.ref_id"""
    )
    con.execute("CREATE INDEX temp.ix_sig_member ON sig_member(release_id)")
    n_marks = con.execute("SELECT count(*) FROM runout_marks").fetchone()[0]
    log(f"  marks             {n_marks:>12,}  ({time.time() - t0:.0f}s)")

    # 3. Runout tokens of the marks' releases.
    con.execute("CREATE TEMP TABLE sig_tok (release_id INT, token TEXT)")
    batch: list[tuple[int, str]] = []
    for rid, toks in _runouts_by_release(
        con, "AND i.release_id IN (SELECT release_id FROM sig_member)"
    ):
        batch += ((rid, t) for t in toks if len(t) <= MAX_TOKEN_LEN)
        if len(batch) >= 100_000:
            con.executemany("INSERT INTO sig_tok VALUES (?, ?)", batch)
            batch = []
    con.executemany("INSERT INTO sig_tok VALUES (?, ?)", batch)
    con.execute("CREATE INDEX temp.ix_sig_tok ON sig_tok(release_id)")
    with_runouts = dict(
        con.execute(
            """SELECT mark_id, count(*) FROM sig_member
               WHERE release_id IN (SELECT release_id FROM sig_tok) GROUP BY 1"""
        ).fetchall()
    )
    con.executemany(
        "UPDATE runout_marks SET with_runouts = ? WHERE id = ?",
        ((n, m) for m, n in with_runouts.items()),
    )
    pairs = [
        (m, t, n)
        for m, t, n in con.execute(
            f"""SELECT s.mark_id, t.token, count(*) FROM sig_member s
                JOIN sig_tok t ON t.release_id = s.release_id
                GROUP BY 1, 2 HAVING count(*) >= {MIN_PAIR}"""
        )
        if n / with_runouts[m] >= MIN_SHARE
    ]
    log(f"  candidate tokens  {len(pairs):>12,}  ({time.time() - t0:.0f}s)")

    # 4. How common each candidate token is across all vinyl with runouts.
    wanted = {t for _, t, _ in pairs}
    df: Counter[str] = Counter()
    total = 0
    for _, toks in _runouts_by_release(con, ""):
        total += 1
        df.update(toks & wanted)
    by_mark: dict[int, list[tuple[float, float, str, int]]] = defaultdict(list)
    for m, t, n in pairs:
        share = n / with_runouts[m]
        lift = share / (df[t] / total) if df[t] else 0.0
        if lift >= MIN_LIFT:
            by_mark[m].append((share, lift, t, n))
    rows: list[tuple[int, str, str, float, float | None, int]] = []
    for m, sig in by_mark.items():
        # rank by how often it's there, weighted by how specific it is
        sig.sort(key=lambda s: -(s[0] * min(s[1], 1000) ** 0.5))
        rows += [
            (m, t, "runout", round(s, 4), round(lift, 1), n) for s, lift, t, n in sig[:MAX_TOKENS]
        ]
    log(f"  vinyl w/ runouts  {total:>12,}  ({time.time() - t0:.0f}s)")

    # 5. ANVs: the credit as written, which editors set to the runout signature.
    anvs: dict[int, Counter[str]] = defaultdict(Counter)
    credits: Counter[int] = Counter()
    for m, anv, n in con.execute(
        """SELECT m.id, c.anv, count(*) FROM sig_credit c
           JOIN runout_marks m ON m.kind = c.kind AND m.ref_id = c.ref_id
           WHERE c.kind = 'engineer' GROUP BY 1, 2"""
    ):
        credits[m] += n
        key = N.runout_key(anv) if anv else None
        if key and len(key) <= MAX_TOKEN_LEN:
            anvs[m][key] += n
    for m, c in anvs.items():
        rows += [
            (m, key, "anv", round(n / credits[m], 4), None, n)
            for key, n in c.most_common(MAX_TOKENS)
            if n >= MIN_ANV_COUNT and n / credits[m] >= MIN_ANV_SHARE
        ]
    con.executemany("INSERT INTO runout_mark_tokens VALUES (?, ?, ?, ?, ?, ?)", rows)

    # 6. Era and genres.
    years: dict[int, list[int]] = defaultdict(list)
    for m, y in con.execute(
        """SELECT s.mark_id, r.year FROM sig_member s JOIN releases r ON r.id = s.release_id
           WHERE r.year IS NOT NULL ORDER BY 1, 2"""
    ):
        years[m].append(y)
    genres: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for m, g, n in con.execute(
        """SELECT s.mark_id, g.genre, count(*) FROM sig_member s
           JOIN release_genres g ON g.release_id = s.release_id GROUP BY 1, 2"""
    ):
        genres[m].append((g, n))
    released = dict(con.execute("SELECT id, releases FROM runout_marks").fetchall())
    con.executemany(
        "UPDATE runout_marks SET year_lo = ?, year_hi = ?, genres = ? WHERE id = ?",
        (
            (
                _percentile(years[m], 0.1) if years[m] else None,
                _percentile(years[m], 0.9) if years[m] else None,
                json.dumps(
                    [
                        [g, round(n / released[m], 2)]
                        for g, n in sorted(genres[m], key=lambda x: -x[1])[:4]
                    ],
                    ensure_ascii=False,
                ),
                m,
            )
            for m in released
        ),
    )
    con.executescript(
        "DROP TABLE temp.sig_credit; DROP TABLE temp.sig_member; DROP TABLE temp.sig_tok;"
    )
    con.commit()
    log(f"  mark tokens       {len(rows):>12,}  ({time.time() - t0:.0f}s)")
    return {"marks": n_marks, "tokens": len(rows)}
