"""A record's level and the fields that go with it (api/record_level.py), and how the
add flow, picking a release and the startup backfill set it."""

from __future__ import annotations

import json

from test_read_once import EMPTY, GREATEST_HITS, add_batch, app_with  # noqa: F401

from deadwax.api import record_level as RL


def rel(rid: int, *, catno: str = "BS 2567", country: str = "US", year: int = 1972) -> dict:
    return {
        "id": rid,
        "master_id": 100,
        "artists_display": "Alice Cooper",
        "title": "Killer",
        "year": year,
        "released": f"{year}-00-00",
        "country": country,
        "labels": [{"name": "Warner Bros. Records", "catno": catno}],
        "tracks": [{"title": "Under My Wheels"}, {"title": "Halo Of Flies"}],
    }


class FakeDB:
    def __init__(self, releases: dict[int, dict], masters: dict[int, dict]):
        self.releases, self.masters = releases, masters

    def release(self, release_id: int) -> dict | None:
        return self.releases.get(release_id)

    def master(self, master_id: int) -> dict | None:
        return self.masters.get(master_id)


DB = FakeDB(
    {1: rel(1), 2: rel(2, catno="K 56005", country="UK"), 9: rel(9, year=1971)},
    {100: {"id": 100, "year": 1971, "main_release_id": 9}},
)


def lvl(level, **more):
    return {
        "level": level,
        "master_id": 100,
        "release_id": None,
        "edition": None,
        "release_ids": [1, 2],
        "note": "a note",
        "runouts_checked": False,
        **more,
    }


def test_album_shows_the_main_release_with_the_original_year_and_no_catno():
    f = RL.from_identification(lvl("album"), DB)
    assert f["level"] == "album" and f["level_by"] == "photos" and f["status"] == "confirmed"
    assert f["release_id"] is None and f["album_release_id"] == 9
    assert (f["artist"], f["title"], f["year"], f["released"]) == (
        "Alice Cooper",
        "Killer",
        1971,
        "1971",
    )
    assert f["label"] is None and f["catno"] is None
    assert f["level_note"] == "a note" and f["tracks"] == "Under My Wheels\nHalo Of Flies"


def test_album_whose_main_release_isnt_vinyl_shows_the_best_contender():
    db = FakeDB({1: rel(1)}, {100: {"id": 100, "year": 1971, "main_release_id": 77}})
    assert RL.from_identification(lvl("album"), db)["album_release_id"] == 1


def test_edition_shows_its_own_label_and_catno():
    edition = {
        "label": "Warner Bros. Records",
        "catno": "K 56005",
        "country": "UK",
        "release_ids": [2],
    }
    f = RL.from_identification(lvl("edition", edition=edition), DB)
    assert f["album_release_id"] == 2 and f["release_id"] is None
    assert (f["label"], f["catno"], f["year"]) == ("Warner Bros. Records", "K 56005", 1971)
    assert json.loads(f["edition_json"]) == edition


def test_pressing_is_the_release_with_an_honest_confidence():
    edition = {
        "label": "Warner Bros. Records",
        "catno": "BS 2567",
        "country": "US",
        "release_ids": [1],
    }
    f = RL.from_identification(lvl("pressing", release_id=1, edition=edition), DB)
    assert f["release_id"] == 1 and f["album_release_id"] is None
    assert f["year"] == 1972  # a pressing keeps its own year
    assert f["match_confidence"] == "medium" and "runouts weren't checked" in f["match_basis"]
    checked = RL.from_identification(
        lvl("pressing", release_id=1, edition=edition, runouts_checked=True), DB
    )
    assert checked["match_confidence"] == "high"


def test_no_level_goes_back_to_draft_keeping_the_note():
    f = RL.from_identification({**lvl(None), "note": "Could be 2 albums: …"}, DB)
    assert f["status"] == "draft" and f["level"] is None and f["release_id"] is None
    assert f["artist"] is None and f["level_note"] == "Could be 2 albums: …"
    assert RL.from_identification(None, DB)["level_note"] == ""


def test_who_decided_decides_whether_it_changes():
    assert RL.recomputable({"status": "draft"})
    assert RL.recomputable({"status": "confirmed", "level_by": "photos", "release_id": 1})
    assert not RL.recomputable({"status": "confirmed", "level_by": "you", "release_id": 1})
    assert not RL.recomputable({"status": "confirmed", "level_by": "discogs", "release_id": 1})
    assert not RL.recomputable({"status": "unmatched"})
    assert not RL.recomputable({"status": "confirmed", "release_id": 1})  # pre-levels pick


def test_covers_land_at_their_level_until_you_pick(app_with):  # noqa: F811
    """Greatest Hits from its covers: two pressings differ only by runout, so it lands as
    the edition (no release picked, a note saying what differs); the textless record
    stays to identify. Picking a pressing makes it yours, and identifying again leaves
    it alone."""
    c, _ = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    first, second = add_batch(c, None)
    assert first["level"] == "edition" and first["level_by"] == "photos"
    assert first["status"] == "confirmed" and first["release_id"] is None
    assert first["album_release_id"] in (3, 5)
    assert first["edition"]["catno"] == "JC 31350" and set(first["edition"]["release_ids"]) == {
        3,
        5,
    }
    assert first["artist"].startswith("Simon &") and first["title"] == "Greatest Hits"
    assert first["year"] == 1972  # the album's original year (master 5000)
    assert "matrix" in first["level_note"]
    assert second["level"] is None and second["status"] == "draft"

    listed = {i["id"]: i for i in c.get("/api/items").json()}
    assert listed[first["id"]]["edition"]["catno"] == "JC 31350"

    url = f"/api/items/{first['id']}"
    picked = c.patch(url, json={"release_id": 5}).json()
    assert (picked["level"], picked["level_by"], picked["release_id"]) == ("pressing", "you", 5)
    assert picked["level_note"] == "" and picked["edition"]["release_ids"] == [5]
    again = c.post(f"{url}/identify").json()
    assert again["level"] == "pressing" and again["release_id"] == 5


def test_typed_runout_takes_it_to_the_pressing(app_with):  # noqa: F811
    c, _ = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    first, _ = add_batch(c, None)
    url = f"/api/items/{first['id']}"
    c.patch(url, json={"runouts": [{"side": "A", "text": "AL 31350-2C PIT"}]})
    got = c.post(f"{url}/identify").json()
    assert (got["level"], got["release_id"], got["match_confidence"]) == ("pressing", 5, "high")
    # and back to the edition when the runout goes
    c.patch(url, json={"runouts": []})
    back = c.post(f"{url}/identify").json()
    assert back["level"] == "edition" and back["release_id"] is None


def test_backfill_gives_older_records_a_level(app_with, collection_db):  # noqa: F811
    """Records from before levels: a picked release is yours; a draft with a stored
    identification gets the level it supports, without calling Claude."""
    c, claude = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    first, second = add_batch(c, None)
    picked = c.post("/api/items").json()
    c.patch(f"/api/items/{picked['id']}", json={"release_id": 1})
    with collection_db.connect() as con:
        con.execute(
            "UPDATE items SET level=NULL, level_by=NULL, level_note=NULL, edition_json=NULL, "
            "album_release_id=NULL"
        )
        con.execute("UPDATE items SET status='draft' WHERE id=?", (first["id"],))
        # results saved before identification stored a level
        row = con.execute("SELECT identify_json FROM items WHERE id=?", (first["id"],)).fetchone()
        result = json.loads(row[0])
        result.pop("level")
        con.execute(
            "UPDATE items SET identify_json=? WHERE id=?", (json.dumps(result), first["id"])
        )

    c2, claude2 = app_with()
    got = {i["id"]: i for i in c2.get("/api/items").json()}
    assert got[first["id"]]["level"] == "edition" and got[first["id"]]["status"] == "confirmed"
    assert (got[picked["id"]]["level"], got[picked["id"]]["level_by"]) == ("pressing", "you")
    assert got[second["id"]]["level"] is None and got[second["id"]]["level_note"] == ""
    assert claude2.requests == []


def test_keep_it_as_this_edition(app_with):  # noqa: F811
    """Your pressing isn't in Discogs: keep the record at its edition, so identifying
    again leaves it alone; and let identification decide again."""
    c, _ = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    first, second = add_batch(c, None)
    url = f"/api/items/{first['id']}"
    kept = c.patch(url, json={"keep_level": True}).json()
    assert (kept["level"], kept["level_by"]) == ("edition", "you")
    assert kept["level_note"].startswith("Kept as this edition: your pressing isn't in Discogs.")
    c.patch(url, json={"runouts": [{"side": "A", "text": "AL 31350-2C PIT"}]})
    again = c.post(f"{url}/identify").json()
    assert (again["level"], again["release_id"]) == ("edition", None)  # left alone

    back = c.patch(url, json={"keep_level": False}).json()
    assert back["level_by"] == "photos"
    assert (back["level"], back["release_id"]) == ("pressing", 5)  # what the photos + runout say

    # only an album or edition can be kept
    assert c.patch(url, json={"keep_level": True}).status_code == 409
    assert c.patch(f"/api/items/{second['id']}", json={"keep_level": True}).status_code == 409


def test_report_with_records_at_every_level(app_with):  # noqa: F811
    c, _ = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    add_batch(c, None)
    res = c.get("/api/report.pdf")
    assert res.status_code == 200 and res.content.startswith(b"%PDF")


def test_preferred_countries_setting_relevels_photo_records(app_with):  # noqa: F811
    """Setting preferred countries re-levels the records the photos placed (locally),
    and leaves the ones you picked alone."""
    c, claude = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    first, _ = add_batch(c, None)
    picked = c.post("/api/items").json()
    c.patch(f"/api/items/{picked['id']}", json={"release_id": 1})
    before = c.get(f"/api/items/{first['id']}").json()
    assert c.get("/api/settings").json()["countries"] == ""

    s = c.patch("/api/settings", json={"countries": "Japan,US"})
    assert s.status_code == 200 and s.json()["countries"] == "Japan,US"
    after = c.get(f"/api/items/{first['id']}").json()
    assert after["identify"]["level"]["country"] in (
        None,
        {"printed": None, "applied": False, "preferred": "US"},
    )
    assert after["updated_at"] == before["updated_at"]  # a recompute isn't a change
    mine = c.get(f"/api/items/{picked['id']}").json()
    assert (mine["level"], mine["level_by"], mine["release_id"]) == ("pressing", "you", 1)
    assert c.patch("/api/settings", json={"countries": "US;DROP"}).status_code == 422
    assert claude.requests == [] or len(claude.requests) == 1  # only the batch's one read
