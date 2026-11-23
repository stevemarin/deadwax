"""Artist sort names from MusicBrainz + Discogs rules (discogs/musicbrainz.py)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from deadwax.api.discogs_db import DiscogsDB
from deadwax.discogs import musicbrainz as mb
from deadwax.discogs import schema
from deadwax.discogs.thin import thin


@pytest.mark.parametrize(
    "name, expected",
    [
        ("The Beatles", "Beatles, The"),
        ("A Flock Of Seagulls", "Flock Of Seagulls, A"),
        ("Steely Dan", "Steely Dan"),
        ("Theatre Of Hate", "Theatre Of Hate"),
        ("The", "The"),
    ],
)
def test_article_moved(name, expected):
    assert mb.article_moved(name) == expected


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Bob Dylan", "Dylan, Bob"),
        ("Johann Strauss Jr.", "Strauss, Johann Jr."),
        ("Madonna", "Madonna"),
        ("Simon & Garfunkel", "Simon & Garfunkel"),
        ("Hall And Oates", "Hall And Oates"),
        ("Luis Borriquero Y Su Amigo El Farfollas", "Luis Borriquero Y Su Amigo El Farfollas"),
        ("Ike Turner With His Kings", "Ike Turner With His Kings"),
    ],
)
def test_person_sorted(name, expected):
    assert mb.person_sorted(name) == expected


@pytest.mark.parametrize(
    "name, mb_sort, expected",
    [
        # MusicBrainz's split on the Discogs spelling, not MusicBrainz's spelling
        ("Frédéric Chopin", "Chopin, Fryderyk", "Chopin, Frédéric"),
        ("Ludwig van Beethoven", "Beethoven, Ludwig van", "Beethoven, Ludwig van"),
        ("Bob Marley & The Wailers", "Marley, Bob & The Wailers", "Marley, Bob & The Wailers"),
        ("Olivia Newton-John", "Newton‐John, Olivia", "Newton-John, Olivia"),  # U+2010
        ("The Beatles", "Beatles, The", "Beatles, The"),
        ("The Dave Brubeck Quartet", "Brubeck, Dave, Quartet, The", "Brubeck, Dave Quartet, The"),
        ("David Oistrach", "Oistrakh, David", None),  # spelt differently: no guidance
        ("Steely Dan", "Steely Dan", None),
        ("Danny Wilson", "Wilson, Danny", "Wilson, Danny"),
        ("Wilsonville Danny", "Wilson, Danny", None),  # only whole words
    ],
)
def test_guided(name, mb_sort, expected):
    assert mb.guided(name, mb_sort) == expected


@pytest.mark.parametrize(
    "name, link, members, personal, expected",
    [
        ("Little Richard", ("Little Richard", "Person"), False, True, "Little Richard"),
        ("Prince", ("Prince", "Person"), False, False, "Prince"),
        (
            "Czech Philharmonic",
            ("Česká filharmonie", "Orchestra"),
            True,
            False,
            "Czech Philharmonic",
        ),
        ("David Oistrach", ("Oistrakh, David", "Person"), False, True, "Oistrach, David"),
        ("Van Morrison (2)", None, False, True, "Morrison, Van"),
        ("The Pretty Things", None, True, False, "Pretty Things, The"),
        ("Kong Kong", None, False, False, "Kong Kong"),  # no signal: as written
    ],
)
def test_sort_name(name, link, members, personal, expected):
    sort, _, _ = mb.sort_name(name, link, has_members=members, personal=personal)
    assert sort == expected


def test_iter_links():
    lines = [
        json.dumps(
            {
                "id": "mb-ac",
                "name": "Alice Cooper",
                "sort-name": "Cooper, Alice",
                "type": "Person",
                "relations": [
                    {"type": "discogs", "url": {"resource": "https://www.discogs.com/artist/2"}},
                    {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/x"}},
                ],
            }
        ),
        json.dumps({"id": "mb-x", "name": "X", "sort-name": "X", "type": None, "relations": []}),
    ]
    assert list(mb.iter_links(iter(lines))) == [
        (2, "mb-ac", "Alice Cooper", "Cooper, Alice", "Person")
    ]


def _db() -> sqlite3.Connection:
    """Alice Cooper the band (1; member Vincent Furnier, 3, whose alias is Alice Cooper the
    person, 2), Jethro Tull (4; member Ian Anderson, 5), Steely Dan (6, MusicBrainz only),
    an unlinked band named after its singer (7, Danko Jones; member 8), a one-person
    project (9, member 10 by the same name and nothing else) and a band whose namesake
    member is spelt differently (11 'RSN', member 12 'Rsn')."""
    con = sqlite3.connect(":memory:")
    con.executescript(schema.TABLES)
    con.executemany(
        "INSERT INTO artists(id, name, realname) VALUES (?, ?, ?)",
        [
            (1, "Alice Cooper", None),
            (2, "Alice Cooper (2)", "Vincent Damon Furnier"),
            (3, "Vincent Furnier", "Vincent Damon Furnier"),
            (4, "Jethro Tull", None),
            (5, "Ian Anderson", "Ian Scott Anderson"),
            (6, "Steely Dan", None),
            (7, "Danko Jones", None),
            (8, "Danko Jones (2)", "Danko Jones"),
            (9, "Satanic Malfunctions", None),
            (10, "Satanic Malfunctions (2)", None),
            (11, "RSN", None),
            (12, "Rsn", "Robert S. Nobody"),
        ],
    )
    con.executemany(
        "INSERT INTO artist_members(group_id, member_id, name) VALUES (?, ?, ?)",
        [(1, 3, "Vincent Furnier"), (4, 5, "Ian Anderson"), (7, 8, "Danko Jones (2)")]
        + [(9, 10, "Satanic Malfunctions (2)"), (11, 12, "Rsn")],
    )
    con.executemany(
        "INSERT INTO artist_aliases(artist_id, alias_id, name) VALUES (?, ?, ?)",
        [(3, 2, "Alice Cooper (2)"), (2, 3, "Vincent Furnier")],
    )
    return con


LINKS = [
    (1, "mb-band", "Alice Cooper", "Alice Cooper", "Group"),  # MusicBrainz: as written
    (2, "mb-person", "Alice Cooper", "Cooper, Alice", "Person"),
    (4, "mb-tull", "Jethro Tull", "Jethro Tull", "Group"),
    (6, "mb-dan", "Steely Dan", "Steely Dan", "Group"),
]


def test_build_named_after_member():
    con = _db()
    counts = mb.build(con, iter(LINKS), dump="20261121-001001", log=lambda _: None)
    got = {a: (s, k, src) for a, s, k, src in con.execute("SELECT * FROM artist_sort")}
    assert got[1] == ("Cooper, Alice", "person", "member")  # the band: rule 1
    assert got[2] == ("Cooper, Alice", "person", "musicbrainz")
    assert got[4] == ("Jethro Tull", "group", "musicbrainz")  # nobody in it by that name
    assert got[5] == ("Anderson, Ian", "person", "discogs")
    assert got[6][0] == "Steely Dan"
    assert got[7] == ("Jones, Danko", "person", "member")
    assert got[9][0] == "Satanic Malfunctions"  # no sign the member is a real person
    assert got[11][0] == "RSN"  # the group's own spelling
    assert counts["named_after_member"] == 3
    assert con.execute("SELECT value FROM meta WHERE key='musicbrainz_dump'").fetchone() == (
        "20261121-001001",
    )


def test_serving_copy_and_lookup(tmp_path: Path):
    """thin keeps release_artists and the sort names of their artists; the app's lookup
    files a release under its first artist."""
    src = tmp_path / "full.sqlite"
    con = _db()
    con.execute("INSERT INTO meta VALUES ('dump_date', '20261101')")
    con.executemany(
        "INSERT INTO releases(id, title, is_vinyl) VALUES (?, ?, ?)",
        [(10, "Killer", 1), (11, "Aqualung", 1), (12, "CD only", 0), (13, "Duet", 1)],
    )
    con.executemany(
        "INSERT INTO release_artists(release_id, position, artist_id, name) VALUES (?,?,?,?)",
        [(10, 0, 1, "Alice Cooper"), (11, 0, 4, "Jethro Tull"), (12, 0, 6, "Steely Dan")]
        + [(13, 0, 6, "Steely Dan"), (13, 1, 4, "Jethro Tull")],
    )
    mb.build(con, iter(LINKS), log=lambda _: None)
    con.commit()
    con.execute("VACUUM INTO ?", (str(src),))
    out = tmp_path / "serving.sqlite"
    thin(src, out, log=lambda _: None)
    s = sqlite3.connect(out)
    assert {a for (a,) in s.execute("SELECT artist_id FROM artist_sort")} == {1, 4, 6}
    db = DiscogsDB(out)
    assert db.artist_sorts([10, 11, 12, 13, 99]) == {
        10: "Cooper, Alice",
        11: "Jethro Tull",
        13: "Steely Dan",
    }


def test_lookup_without_sort_table(tmp_path: Path):
    path = tmp_path / "old.sqlite"
    sqlite3.connect(path).executescript(schema.TABLES)
    assert DiscogsDB(path).artist_sorts([1]) == {}
