"""Build the SQLite DB from fixtures and check the data landed correctly."""


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()


def test_counts_and_meta(db):
    meta = dict(db.execute("SELECT key, value FROM meta"))
    assert meta["dump_date"] == "20261101"
    assert meta["count_labels"] == "300"
    assert meta["count_artists"] == "300"
    assert meta["count_releases"] == "8"
    assert meta["count_masters"] == "3"


def test_release_core_fields(db):
    r = one(
        db,
        "SELECT title, country, year, master_id, is_main_release, is_vinyl, "
        "vinyl_discs, format_summary, artists_display FROM releases WHERE id=1",
    )
    assert r == (
        "Stockholm",
        "Sweden",
        1999,
        1660109,
        1,
        1,
        2,
        '2×Vinyl (12", 33 ⅓ RPM)',
        "The Persuader",
    )


def test_artists_display_uses_anv_join_and_strips_suffix(db):
    assert one(db, "SELECT artists_display FROM releases WHERE id=3")[0] == "Simon & Art Garfunkel"


def test_mixed_formats(db):
    r = one(db, "SELECT is_vinyl, vinyl_discs, format_summary FROM releases WHERE id=3")
    assert r == (1, 1, "Vinyl (LP, Compilation, Gatefold), CD (Album)")
    assert one(db, "SELECT is_vinyl, vinyl_discs FROM releases WHERE id=4") == (0, None)


def test_catno_lookup_normalized(db):
    rows = db.execute("SELECT release_id FROM release_labels WHERE catno_key = 'SK026'").fetchall()
    assert rows == [(2,), (2,)]
    assert one(db, "SELECT catno_key FROM release_labels WHERE release_id=4")[0] is None


def test_barcode_lookup_both_forms(db):
    rows = db.execute(
        "SELECT DISTINCT release_id FROM release_identifiers "
        "WHERE type='Barcode' AND value_key='74643135016'"
    ).fetchall()
    assert rows == [(3,)]


def test_runouts_per_side(db):
    rows = db.execute(
        "SELECT description, value FROM release_identifiers "
        "WHERE release_id=1 AND type='Matrix / Runout' ORDER BY rowid"
    ).fetchall()
    assert [d for d, _ in rows] == [
        "A-side runout",
        "B-side runout",
        "C-side runout",
        "D-side runout",
    ]


def test_sub_tracks_and_track_credits(db):
    tracks = db.execute(
        "SELECT idx, parent_idx, position, title FROM release_tracks "
        "WHERE release_id=3 ORDER BY idx"
    ).fetchall()
    assert tracks == [
        (0, None, None, "Medley"),
        (1, 0, "A1a", "Part One"),
        (2, 0, "A1b", "Part Two"),
        (3, None, "A2", "Mrs. Robinson"),
    ]
    credits = db.execute(
        "SELECT track_idx, kind, name, role FROM release_track_artists "
        "WHERE release_id=3 ORDER BY track_idx"
    ).fetchall()
    assert credits == [(1, "main", "Simon (2)", None), (3, "extra", "Hal Blaine", "Drums")]


def test_companies_series_videos(db):
    assert (
        one(
            db,
            "SELECT name FROM release_companies WHERE release_id=1 "
            "AND entity_type_name='Pressed By'",
        )[0]
        == "MPO"
    )
    assert one(db, "SELECT name, catno FROM release_series WHERE release_id=3") == (
        "Gold Series",
        "GS-7",
    )
    assert (
        one(db, "SELECT count(*) FROM videos WHERE entity_kind='release' AND entity_id=1")[0] == 1
    )


def test_master_unknown_year_is_null(db):
    assert one(db, "SELECT year FROM masters WHERE id=114")[0] is None
    assert one(db, "SELECT year, main_release_id FROM masters WHERE id=113") == (2002, 116925)


def test_labels_parent_and_sublabels(db):
    # Planet E (id 1) has sublabels listed; those sublabels are separate records.
    assert one(db, "SELECT name FROM labels WHERE id=1")[0] == "Planet E"
    assert one(db, "SELECT count(*) FROM label_urls WHERE label_id=1")[0] > 5


def test_artist_children(db):
    assert one(db, "SELECT realname FROM artists WHERE id=1")[0] == "Jesper Dahlbäck"
    assert one(db, "SELECT count(*) FROM artist_aliases WHERE artist_id=1")[0] == 7
    assert {m for (m,) in db.execute("SELECT member_id FROM artist_members WHERE group_id=2")} == {
        26,
        27,
    }


def test_fts_search(db):
    # accent-insensitive title/track search, catno with or without space
    assert one(db, "SELECT rowid FROM release_fts WHERE release_fts MATCH 'ostermalm'")[0] == 1
    hits = {
        r
        for (r,) in db.execute(
            "SELECT rowid FROM release_fts WHERE release_fts MATCH ?", ('catnos:"SK026"',)
        )
    }
    assert hits == {2}
    assert (
        one(db, "SELECT rowid FROM release_fts WHERE release_fts MATCH 'garfunkel AND robinson'")[0]
        == 3
    )


def test_thin_serving_copy(db, tmp_path):
    """The serving copy keeps vinyl releases and only the tables the app reads, and
    matching, search and release pages work the same on it."""
    import sqlite3

    from deadwax.api.discogs_db import DiscogsDB
    from deadwax.discogs.thin import KEEP, thin
    from deadwax.identify.match import Evidence, match

    src = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])
    out = tmp_path / "serving.sqlite"
    counts = thin(src, out, log=lambda *_: None)
    con = sqlite3.connect(out)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"releases", *KEEP} <= tables
    assert not {"artists", "labels", "master_artists", "videos"} & tables
    # the masters of vinyl releases (original year, main release) for album-level records
    masters = {r[0] for r in con.execute("SELECT id FROM masters")}
    used = {r[0] for r in con.execute("SELECT master_id FROM releases WHERE master_id > 0")}
    assert masters == {5000} and masters <= used  # 113 and 114 have no vinyl releases
    # of the credits, only who cut / mastered it (runout signatures need them)
    assert {"runout_marks", "runout_mark_tokens"} <= tables
    roles = {r[0] for r in con.execute("SELECT role FROM release_extraartists")}
    assert roles == {"Lacquer Cut By"}  # the fixture's 'Drums' credit is left out
    ids = {r[0] for r in con.execute("SELECT id FROM releases")}
    assert 4 not in ids and ids == {1, 2, 3, 5, 6, 7, 8}  # release 4 is CD-only
    assert counts["releases"] == 7
    assert con.execute("SELECT count(*) FROM release_labels WHERE release_id=4").fetchone()[0] == 0
    # indexes came along
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_release_labels_catno", "ix_release_identifiers_key", "ix_releases_vinyl"} <= idx

    # same answers as the full DB
    ev = Evidence(catnos=["JC 31350"], runouts=["AL 31350-2C PIT"])
    assert [c.release_id for c in match(con, ev)][:2] == [c.release_id for c in match(db, ev)][:2]
    served = DiscogsDB(out)
    assert served.release(5)["title"] == DiscogsDB(src).release(5)["title"]
    assert [r["id"] for r in served.search("stockholm")] == [
        r["id"] for r in DiscogsDB(src).search("stockholm")
    ]
    meta = dict(con.execute("SELECT key, value FROM meta"))
    assert meta["serving_copy_of"] == src.name
