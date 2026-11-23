"""Runout signatures learned from credits + runouts (discogs/signatures.py)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from deadwax.discogs import schema, signatures


def _db() -> sqlite3.Connection:
    """1000 vinyl releases: 40 cut by 'Bob Ludwig' (most with RL / MASTERDISK in the
    runouts, credited as 'RL'), 120 pressed at 'Terre Haute' (T1 in the runouts),
    the rest unrelated. A1/B1 suffixes are everywhere, so they mark nobody."""
    con = sqlite3.connect(":memory:")
    con.executescript(schema.TABLES)
    rows_r, rows_i, rows_e, rows_c, rows_g = [], [], [], [], []
    for rid in range(1, 1001):
        year = 1975 + rid % 10
        rows_r.append((rid, year, 1))
        marks = [f"MATRIX{rid}", "A1"]
        if rid <= 40:
            rows_e.append((rid, 7, "Bob Ludwig", "RL" if rid <= 30 else None, "Lacquer Cut By"))
            rows_g.append((rid, "Rock"))
            if rid <= 34:
                marks += ["RL", "MASTERDISK"]
        if 100 < rid <= 220:
            rows_c.append((rid, 9, "Columbia Records Pressing Plant, Terre Haute", "Pressed By"))
            marks.append("T1")
            rows_g.append((rid, "Jazz"))
        if 100 < rid <= 220:
            marks.append("[anvil symbol]")  # an editor's note, not part of the runout
        rows_i.append((rid, "Matrix / Runout", "Side A runout", " ".join(marks)))
    # a drummer credit on the same releases must not become a mark
    rows_e += [(rid, 8, "Some Drummer", None, "Drums") for rid in range(1, 60)]
    con.executemany("INSERT INTO releases(id, year, is_vinyl) VALUES (?, ?, ?)", rows_r)
    con.executemany(
        "INSERT INTO release_identifiers(release_id, type, description, value) VALUES (?,?,?,?)",
        rows_i,
    )
    con.executemany(
        "INSERT INTO release_extraartists(release_id, artist_id, name, anv, role) "
        "VALUES (?,?,?,?,?)",
        rows_e,
    )
    con.executemany(
        "INSERT INTO release_companies(release_id, company_id, name, entity_type_name) "
        "VALUES (?,?,?,?)",
        rows_c,
    )
    con.executemany("INSERT INTO release_genres VALUES (?, ?)", rows_g)
    return con


@pytest.fixture(scope="module")
def built():
    con = _db()
    counts = signatures.build(con, log=lambda *_: None)
    yield con, counts
    con.close()


def _tokens(con, name, source="runout"):
    return {
        t: (share, lift)
        for t, share, lift in con.execute(
            "SELECT k.token, k.share, k.lift FROM runout_mark_tokens k "
            "JOIN runout_marks m ON m.id = k.mark_id WHERE m.name = ? AND k.source = ?",
            (name, source),
        )
    }


def test_engineer_signature_from_runouts_and_anv(built):
    con, counts = built
    assert counts["marks"] == 2  # Ludwig and the plant; not the drummer
    rl = _tokens(con, "Bob Ludwig")
    assert set(rl) == {"RL", "MASTERDISK"}  # A1 is everywhere, MATRIXn too rare
    share, lift = rl["RL"]
    assert share == pytest.approx(34 / 40)
    assert lift == pytest.approx((34 / 40) / (34 / 1000), abs=0.1)
    assert set(_tokens(con, "Bob Ludwig", "anv")) == {"RL"}


def test_plant_mark(built):
    con, _ = built
    # brackets and "symbol" are the editor's; the word naming the mark is kept
    assert set(_tokens(con, "Columbia Records Pressing Plant, Terre Haute")) == {"T1", "ANVIL"}


def test_marks_carry_role_era_and_genres(built):
    con, _ = built
    kind, role, n, with_r, lo, hi, genres = con.execute(
        "SELECT kind, role, releases, with_runouts, year_lo, year_hi, genres "
        "FROM runout_marks WHERE name = 'Bob Ludwig'"
    ).fetchone()
    assert (kind, role, n, with_r) == ("engineer", "Lacquer Cut By", 40, 40)
    assert (lo, hi) == (1976, 1984)  # 10th–90th percentile
    assert json.loads(genres) == [["Rock", 1.0]]


def test_rebuild_replaces(built):
    con, counts = built
    again = signatures.build(con, log=lambda *_: None)
    assert again == counts
    assert con.execute("SELECT count(*) FROM runout_marks").fetchone()[0] == 2


def test_too_few_releases_is_no_mark():
    con = _db()
    con.execute("DELETE FROM release_companies WHERE release_id > 150")  # 50 < 100 left
    signatures.build(con, log=lambda *_: None)
    names = {r[0] for r in con.execute("SELECT name FROM runout_marks")}
    assert names == {"Bob Ludwig"}
