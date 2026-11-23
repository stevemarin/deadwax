"""Typed runout marks scored through the candidates' credits, and questions about whose
mark is in the runout (identify/marks.py, match.py, pressings.py)."""

from __future__ import annotations

import sqlite3

import pytest

from deadwax.discogs import schema, signatures
from deadwax.identify import marks as M
from deadwax.identify import pressings as P
from deadwax.identify.match import Evidence, match

TERRE_HAUTE, PITMAN, LUDWIG, SAX, GRAY = 9, 10, 7, 8, 11


@pytest.fixture(scope="module")
def con():
    """Four pressings of one album whose runouts all list only 'AL 31350': only the
    credits tell them apart. 1 = Terre Haute / Bob Ludwig, 2 = Pitman / Doug Sax,
    3 = no credits, 4 = a 2015 reissue with no credits."""
    c = sqlite3.connect(":memory:")
    c.executescript(schema.TABLES)
    c.executescript(schema.INDEXES)
    for rid, year in ((1, 1972), (2, 1972), (3, 1972), (4, 2015)):
        c.execute(
            "INSERT INTO releases(id, title, artists_display, year, country, master_id, "
            "is_vinyl, vinyl_discs, format_summary) VALUES (?, 'Greatest Hits', "
            "'Simon & Garfunkel', ?, 'US', 100, 1, 1, 'Vinyl (LP)')",
            (rid, year),
        )
        c.execute(
            "INSERT INTO release_labels VALUES (?, 1, 1, 'Columbia', 'KC 31350', 'KC31350')",
            (rid,),
        )
        c.execute(
            "INSERT INTO release_identifiers VALUES (?, 'Matrix / Runout', 'Side A', "
            "'AL 31350', 'AL31350')",
            (rid,),
        )
    c.executemany(
        "INSERT INTO release_companies VALUES (?, ?, ?, NULL, 23, 'Pressed By')",
        [(1, TERRE_HAUTE, "Columbia, Terre Haute"), (2, PITMAN, "Columbia, Pitman")],
    )
    c.executemany(
        "INSERT INTO release_extraartists VALUES (?, ?, ?, NULL, ?, NULL)",
        [(1, LUDWIG, "Bob Ludwig", "Lacquer Cut By"), (2, SAX, "Doug Sax", "Mastered By")],
    )
    c.executescript(signatures.DDL)
    c.executemany(
        "INSERT INTO runout_marks(id, kind, ref_id, name, role, releases, with_runouts, "
        "year_lo, year_hi) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (1, "engineer", LUDWIG, "Bob Ludwig", "Lacquer Cut By", 19000, 15000, 1974, 2018),
            (2, "engineer", SAX, "Doug Sax", "Mastered By", 5000, 4000, 1974, 2003),
            (3, "engineer", GRAY, "Kevin Gray", "Lacquer Cut By", 6000, 5300, 1995, 2024),
            (
                4,
                "company",
                TERRE_HAUTE,
                "Columbia, Terre Haute",
                "Pressed By",
                31000,
                30000,
                1965,
                1980,
            ),
            (5, "company", PITMAN, "Columbia, Pitman", "Pressed By", 29000, 28000, 1962, 1985),
        ],
    )
    c.executemany(
        "INSERT INTO runout_mark_tokens VALUES (?,?,?,?,?,?)",
        [
            (1, "RL", "runout", 0.31, 125.0, 4700),
            (2, "TML", "runout", 0.36, 131.0, 1400),
            (3, "KPG", "runout", 0.85, 605.0, 4500),
            (4, "T1", "runout", 0.31, 40.0, 9300),
            (4, "TI", "runout", 0.16, 59.0, 4800),
            (5, "P", "runout", 0.87, 37.0, 24000),
        ],
    )
    c.executescript(schema.FTS)
    yield c
    c.close()


BASE = {"catnos": ["KC 31350"], "artist": "Simon & Garfunkel", "title": "Greatest Hits"}


def _ranked(con, typed):
    cands = match(con, Evidence(**BASE, runouts=[("A", typed)]))
    return [c.release_id for c in cands], {c.release_id: c for c in cands}


def test_marks_count_through_credits(con):
    order, by = _ranked(con, "AL 31350 T1 RL")
    assert order[0] == 1 and order[-1] == 2  # credited for both / contradicted on both
    assert "T1: credits say pressed by Columbia, Terre Haute" in by[1].reasons
    assert any(
        r.startswith("T1 is Columbia, Terre Haute's; credits say pressed by") for r in by[2].reasons
    )
    # no credits: 3 neither gains nor loses; the 2015 reissue can't carry a mark from a
    # plant that pressed 1965–1980
    assert by[3].score - by[4].score == pytest.approx(M.ERA)
    # credits are second-hand: capped below what the runouts themselves can give
    assert by[1].score - by[3].score == pytest.approx(min(2 * M.SUPPORT, M.CAP))
    assert by[3].score - by[2].score == pytest.approx(
        M.CONTRADICT["plant"] + M.CONTRADICT["engineer"]
    )


def test_era_of_a_mark(con):
    """KPG (Kevin Gray, 1995–2024) on a record: the 2015 reissue, not a 1972 pressing."""
    order, by = _ranked(con, "AL 31350 KPG")
    assert order[0] == 4
    assert by[3].score - by[4].score == pytest.approx(-M.ERA)
    assert any("1995–2024" in r for r in by[3].reasons)


def test_a_suffix_is_not_a_mark(con):
    """Right after the matrix number '1A' is the suffix, whoever else writes it; 'P'
    isn't shaped like a suffix, so it's Pitman's mark."""
    found = M.lookup(con, ["P"])
    one_a = M.Mark("1A", "company", 99, "Some Plant", "plant", "Pressed By", 0.9, 9000, None, None)
    found["1A"] = [one_a]
    assert set(M.mark_tokens([("A", "AL 31350 1A P")], found)) == {"P"}
    assert set(M.mark_tokens([("A", "AL 31350 P")], found)) == {"P"}


def test_runouts_that_show_the_mark_are_not_scored_twice():
    m = M.Mark("T1", "company", 9, "TH", "plant", "Pressed By", 0.3, 30000, 1965, 1980)
    credits = [M.Credit("company", 10, "Pitman", "Pressed By")]
    assert M.credit_points({"T1": [m]}, credits, {"AL", "31350", "TI"}, 1972) == (0.0, [])
    assert M.credit_points({"T1": [m]}, credits, {"AL", "31350"}, 1972)[0] < 0


def test_ambiguous_marks_only_support():
    """'S' is several engineers' and a plant's mark: a candidate crediting one of them
    gains; one crediting someone else isn't contradicted."""
    a = M.Mark(
        "S", "engineer", 1, "Karl Schick", "engineer", "Lacquer Cut By", 0.99, 2600, 1970, 1990
    )
    b = M.Mark(
        "S", "engineer", 2, "Gerhard Schulze", "engineer", "Lacquer Cut By", 0.99, 1800, 1970, 1990
    )
    other = [M.Credit("engineer", 3, "Someone Else", "Lacquer Cut By")]
    assert M.credit_points({"S": [a, b]}, other, set(), 1980) == (0.0, [])
    schulze = [M.Credit("engineer", 2, "Gerhard Schulze", "Lacquer Cut By")]
    assert M.credit_points({"S": [a, b]}, schulze, set(), 1980)[0] == M.SUPPORT


def test_question_whose_plant_mark(con):
    cands = [{**c.summary, "score": c.score} for c in match(con, Evidence(**BASE))]
    ids = [c["id"] for c in cands]
    q = P.next_question(cands, ids)
    assert q["key"] == "mark:plant"
    opts = {o["label"]: set(o["release_ids"]) for o in q["options"]}
    # entries crediting no plant (3, 4) can't be ruled out by the answer; "none of these"
    # keeps just them
    assert opts == {
        "“T1” or “TI” (Columbia, Terre Haute)": {1, 3, 4},
        "“P” (Columbia, Pitman)": {2, 3, 4},
        P.NONE_OF_THESE: {3, 4},
    }
    assert q["hint"] == P.RUNOUT_HINT
    # typed a plant mark already: not asked again
    q2 = P.next_question(cands, ids, readings=[("A", "AL 31350 1A T1")])
    assert q2 is None or q2["key"] != "mark:plant"


def test_single_letters_only_support():
    """RCA's 'I' is also any stray I: a single letter never counts against a candidate."""
    i = M.Mark(
        "I", "company", 5, "RCA Indianapolis", "plant", "Pressed By", 0.87, 25000, 1956, 1982
    )
    pitman = [M.Credit("company", 10, "Pitman", "Pressed By")]
    assert M.credit_points({"I": [i]}, pitman, set(), 1970) == (0.0, [])
    rca = [M.Credit("company", 5, "RCA Indianapolis", "Pressed By")]
    assert M.credit_points({"I": [i]}, rca, set(), 1970)[0] == M.SUPPORT


def test_weak_credits_and_marks_dont_contradict():
    th = M.Mark("T1", "company", 9, "TH", "plant", "Pressed By", 0.31, 30000, 1965, 1980)
    label_co = [M.Credit("company", 50, "Pop Art Records", "Manufactured By")]
    assert M.credit_points({"T1": [th]}, label_co, set(), 1972) == (0.0, [])
    tiny = M.Mark("FUNK", "company", 7, "Sky Onion", "studio", "Mastered At", 0.9, 40, 2010, 2015)
    other = [M.Credit("company", 8, "Elsewhere", "Mastered At")]
    assert M.credit_points({"FUNK": [tiny]}, other, set(), 2012) == (0.0, [])


def test_marks_still_in_use_have_no_era_end():
    mpo = M.Mark("MPO", "company", 1, "MPO", "plant", "Pressed By", 0.94, 60000, 1984, 2020)
    assert M.credit_points({"MPO": [mpo]}, [], set(), 2026) == (0.0, [])
    assert M.credit_points({"MPO": [mpo]}, [], set(), 1960)[0] == -M.ERA


def test_numbers_and_suffix_codes_are_never_marks(con):
    con.executemany(
        "INSERT INTO runout_mark_tokens VALUES (?,?,?,?,?,?)",
        [(4, "14", "runout", 0.5, 90.0, 100), (4, "1A", "runout", 0.5, 90.0, 100)],
    )
    con.execute("INSERT INTO runout_mark_tokens VALUES (1, 'C', 'anv', 0.9, NULL, 500)")
    assert M.lookup(con, ["14", "1A", "C", "T1"]).keys() == {"T1"}
    con.execute("DELETE FROM runout_mark_tokens WHERE token IN ('14', '1A', 'C')")
