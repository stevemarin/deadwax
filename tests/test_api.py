import io

import pytest
from conftest import sqlite_only
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture
def client(tmp_path, db):
    from deadwax.api.app import create_app

    # `db` fixture is the built fixture Discogs DB; find its path
    path = db.execute("PRAGMA database_list").fetchone()[2]
    app = create_app(
        data_dir=tmp_path, discogs_path=type(tmp_path)(path), web_dist=tmp_path / "nope"
    )
    return TestClient(app)


def jpeg(w=1200, h=900, exif_gps=False) -> bytes:
    img = Image.new("RGB", (w, h), (200, 30, 30))
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation: rotate 90 -> output should be h x w
    if exif_gps:
        exif[0x8825] = {2: (40.0, 0.0, 0.0)}
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_item_lifecycle_with_photos(client, tmp_path):
    item = client.post("/api/items").json()
    assert item["status"] == "draft" and item["photos"] == []

    r = client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "front"},
        files={"file": ("a.jpg", jpeg(exif_gps=True), "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    photo = r.json()
    assert (photo["width"], photo["height"]) == (900, 1200)  # EXIF rotation applied

    saved = Image.open(tmp_path / "photos" / item["id"] / f"{photo['id']}.jpg")
    assert not saved.getexif()  # metadata (incl. GPS) stripped
    assert client.get(photo["thumb"]).status_code == 200

    # same single role replaces; 'other' accumulates
    client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "front"},
        files={"file": ("b.jpg", jpeg(), "image/jpeg")},
    )
    for _ in range(2):
        client.post(
            f"/api/items/{item['id']}/photos",
            data={"role": "other"},
            files={"file": ("c.jpg", jpeg(), "image/jpeg")},
        )
    roles = sorted(p["role"] for p in client.get(f"/api/items/{item['id']}").json()["photos"])
    assert roles == ["front", "other", "other"]

    listed = client.get("/api/items").json()
    assert listed[0]["photo_count"] == 3 and listed[0]["cover_thumb"].endswith("_thumb.jpg")

    assert client.delete(f"/api/items/{item['id']}").status_code == 204
    assert client.get(f"/api/items/{item['id']}").status_code == 404
    assert not (tmp_path / "photos" / item["id"]).exists()
    assert all(i["id"] != item["id"] for i in client.get("/api/items").json())
    assert client.delete(f"/api/items/{item['id']}").status_code == 404
    assert client.patch(f"/api/items/{item['id']}", json={"notes": "x"}).status_code == 404


def test_deletes_leave_tombstones(client, collection_db):
    """Deleted items and photos stay as rows with deleted_at, so a later sync can
    propagate the delete instead of resurrecting the record."""
    item = client.post("/api/items").json()
    photo = client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "front"},
        files={"file": ("a.jpg", jpeg(), "image/jpeg")},
    ).json()
    assert client.delete(f"/api/photos/{photo['id']}").status_code == 204
    assert client.get(f"/api/items/{item['id']}").json()["photos"] == []
    assert client.delete(f"/api/photos/{photo['id']}").status_code == 404
    client.delete(f"/api/items/{item['id']}")

    with collection_db.connect() as con:
        (item_dead,) = con.execute(
            "SELECT deleted_at FROM items WHERE id=?", (item["id"],)
        ).fetchone()
        (photo_dead,) = con.execute(
            "SELECT deleted_at FROM photos WHERE id=?", (photo["id"],)
        ).fetchone()
    assert item_dead is not None and photo_dead is not None


def test_deleted_record_keeps_nothing_but_the_tombstone(client, collection_db):
    item = client.post("/api/items").json()
    client.patch(
        f"/api/items/{item['id']}",
        json={"release_id": 1, "notes": "private note", "value": 99, "media_grade": "NM"},
    )
    client.delete(f"/api/items/{item['id']}")
    with collection_db.connect() as con:
        row = con.execute("SELECT * FROM items WHERE id=?", (item["id"],)).fetchone()
    kept = {k for k, v in dict(row).items() if v is not None}
    assert kept == {"id", "status", "user_id", "created_at", "updated_at", "deleted_at"}


def test_rejects_bad_uploads(client):
    item = client.post("/api/items").json()
    bad_role = client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "selfie"},
        files={"file": ("a.jpg", jpeg(), "image/jpeg")},
    )
    assert bad_role.status_code == 422
    junk = client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "front"},
        files={"file": ("a.jpg", b"not an image", "image/jpeg")},
    )
    assert junk.status_code == 422


def test_search_and_confirm(client):
    assert client.get("/api/health").json()["discogs_db"] is True
    by_text = client.get("/api/search", params={"q": "persuader stockholm"}).json()
    assert [r["id"] for r in by_text] == [1]
    by_catno = client.get("/api/search", params={"q": "sk-026"}).json()
    assert [r["id"] for r in by_catno] == [2]
    by_barcode = client.get("/api/search", params={"q": "0 7464-31350-1 6"}).json()
    assert by_barcode[0]["id"] == 3
    # CD-only release excluded unless asked
    assert client.get("/api/search", params={"q": "no label release"}).json() == []

    item = client.post("/api/items").json()
    done = client.patch(f"/api/items/{item['id']}", json={"release_id": 1}).json()
    assert done.get("status") == "confirmed", done
    assert (done["artist"], done["title"], done["catno"], done["year"]) == (
        "The Persuader",
        "Stockholm",
        "SK032",
        1999,
    )

    rel = client.get("/api/releases/3").json()
    assert rel["tracks"][1]["position"] == "A1a"
    assert {i["type"] for i in rel["identifiers"]} == {"Barcode", "Matrix / Runout"}


def test_search_without_db(tmp_path):
    from deadwax.api.app import create_app

    c = TestClient(
        create_app(
            data_dir=tmp_path, discogs_path=tmp_path / "missing.sqlite", web_dist=tmp_path / "nope"
        )
    )
    assert c.get("/api/health").json()["discogs_db"] is False
    assert c.get("/api/search", params={"q": "x"}).status_code == 503


def test_identify_from_barcode_photo(client, tmp_path):
    from test_identify import barcode_photo

    barcode_photo(tmp_path / "back.jpg")
    item = client.post("/api/items").json()
    with open(tmp_path / "back.jpg", "rb") as fh:
        client.post(
            f"/api/items/{item['id']}/photos",
            data={"role": "back"},
            files={"file": ("b.jpg", fh, "image/jpeg")},
        )
    out = client.post(f"/api/items/{item['id']}/identify").json()
    ident = out["identify"]
    assert ident["barcodes"][0]["text"] == "0074643135016"
    assert ident["candidates"][0]["id"] == 3
    assert ident["extraction"] is None and ident["warnings"] == []  # matching is local
    read = client.post(f"/api/items/{item['id']}/identify?read=true").json()["identify"]
    assert any("ANTHROPIC_API_KEY" in w for w in read["warnings"])
    # stored: a fresh GET returns the same result without re-running
    assert client.get(f"/api/items/{item['id']}").json()["identify"]["candidates"][0]["id"] == 3


def test_identify_needs_photos(client):
    item = client.post("/api/items").json()
    assert client.post(f"/api/items/{item['id']}/identify").status_code == 422


def test_rating_and_match_confidence(client):
    item = client.post("/api/items").json()
    url = f"/api/items/{item['id']}"
    got = client.patch(url, json={"rating": 4}).json()
    assert got["rating"] == 4 and "price" not in got
    assert client.patch(url, json={"rating": 6}).status_code == 422
    assert client.patch(url, json={"rating": None}).json()["rating"] is None  # null clears
    summary = client.get("/api/items").json()[0]
    assert "tracks" not in summary and "price" not in summary

    # a manual Discogs pick: no measured certainty until you set one
    got = client.patch(url, json={"release_id": 1}).json()
    assert got["match_confidence"] is None
    assert got["match_basis"] == "You chose it from a Discogs search."
    got = client.patch(url, json={"match_confidence": "high"}).json()
    assert got["match_confidence"] == "high" and got["match_basis"]
    assert client.patch(url, json={"match_confidence": "sure"}).status_code == 422


def test_match_confidence_from_identification(client, tmp_path, collection_db):
    """Choosing the release your answers narrowed it to records how."""
    from deadwax.api.store import Store

    item = client.post("/api/items").json()
    store = Store(collection_db, tmp_path / "photos")
    store.save_identify(
        item["id"],
        {
            "candidates": [{"id": 1, "score": 40}, {"id": 2, "score": 38}],
            "assessment": {"verdict": "pressing", "release_ids": [1, 2]},
            "narrow": {
                "candidate_ids": [2],
                "choice": 2,
                "question": None,
                "asked": ["stamp:STERLING"],
                "answers": [
                    {
                        "question": "Is the word “STERLING” stamped or etched in the runout?",
                        "answer": "Yes",
                    }
                ],
            },
        },
    )
    url = f"/api/items/{item['id']}"
    got = client.patch(url, json={"release_id": 2}).json()
    assert got["match_confidence"] == "medium"
    assert "STERLING" in got["match_basis"]
    # picking the other pressing yourself is less certain
    got = client.patch(url, json={"release_id": 1}).json()
    assert got["match_confidence"] == "medium"
    assert got["match_basis"].startswith("You picked it from the photo matches")


@sqlite_only
def test_old_collection_db_migrates(tmp_path, db):
    """price is dropped, raw Discogs dates are normalized, and matched items get a
    match certainty, all without changing updated_at."""
    import sqlite3

    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])
    c = TestClient(create_app(data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "nope"))
    item = c.post("/api/items").json()
    c.patch(f"/api/items/{item['id']}", json={"release_id": 1})
    con = sqlite3.connect(tmp_path / "collection.sqlite")
    with con:
        con.execute("ALTER TABLE items ADD COLUMN price REAL")
        con.execute(
            "UPDATE items SET price=9.99, released='1999-03-00', "
            "match_confidence=NULL, match_basis=NULL"
        )
    before = c.get(f"/api/items/{item['id']}").json()["updated_at"]

    c = TestClient(create_app(data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "nope"))
    after = c.get(f"/api/items/{item['id']}").json()
    assert "price" not in after
    assert after["released"] == "1999-03"
    assert after["match_basis"] == "You chose it from a Discogs search."
    assert after["updated_at"] == before
    cols = {r[1] for r in con.execute("PRAGMA table_info(items)")}
    assert "price" not in cols


def test_collection_search(client):
    first = client.post("/api/items").json()
    client.patch(
        f"/api/items/{first['id']}", json={"release_id": 1, "notes": "from a car boot sale"}
    )
    other = client.post("/api/items").json()
    client.patch(f"/api/items/{other['id']}", json={"release_id": 2})
    confirmed = client.get(f"/api/items/{first['id']}").json()
    assert confirmed["released"] and "tracks" not in confirmed

    def search(q, field=None):
        r = client.get("/api/items/search", params={"q": q, **({"field": field} if field else {})})
        assert r.status_code == 200, r.text
        return r.json()

    # prefix match while typing, any field; counts say which field it hit
    res = search("stockh")
    assert [i["id"] for i in res["items"]] == [first["id"]]
    assert res["fields"]["album"] == 1 and res["fields"]["artist"] == 0
    assert search("persuader")["fields"]["artist"] == 1
    assert search("car boot")["fields"]["notes"] == 1
    # catalog numbers match however they're typed
    for q in ("SK032", "sk-032", "sk 032"):
        assert [i["id"] for i in search(q)["items"]] == [first["id"]], q
    # narrowing to a field
    assert search("stockholm", "artist")["items"] == []
    assert len(search("stockholm", "album")["items"]) == 1
    # track titles are searchable as songs
    song = client.get("/api/releases/1").json()["tracks"][0]["title"]
    assert search(song, "song")["fields"]["song"] >= 1
    # junk and bad fields
    assert search("!!!")["items"] == []
    assert client.get("/api/items/search", params={"q": "x", "field": "nope"}).status_code == 422
    # deleted items leave the index
    client.delete(f"/api/items/{first['id']}")
    assert search("stockholm")["items"] == []


def test_backfills_release_details(tmp_path, db, collection_db):
    """Items matched before released/tracks existed get them on the next start."""
    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])
    c = TestClient(create_app(data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "nope"))
    item = c.post("/api/items").json()
    c.patch(f"/api/items/{item['id']}", json={"release_id": 1})
    with collection_db.connect() as con:
        con.execute("UPDATE items SET released=NULL, tracks=NULL")
    before = c.get(f"/api/items/{item['id']}").json()["updated_at"]

    c = TestClient(create_app(data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "nope"))
    after = c.get(f"/api/items/{item['id']}").json()
    assert after["released"] and after["updated_at"] == before
    song = c.get("/api/releases/1").json()["tracks"][0]["title"]
    assert c.get("/api/items/search", params={"q": song}).json()["items"]


def test_typed_runouts(client):
    """Type the runouts (no photos needed) and identify from them."""
    item = client.post("/api/items").json()
    url = f"/api/items/{item['id']}"
    assert client.post(f"{url}/identify").status_code == 422  # nothing to go on yet

    got = client.patch(
        url,
        json={"runouts": [{"side": "A", "text": " AL 31350-2C PIT "}, {"side": "B", "text": ""}]},
    ).json()
    assert got["runouts"] == [{"side": "A", "text": "AL 31350-2C PIT"}]  # trimmed, empties dropped
    assert client.patch(url, json={"runouts": [{"side": "Z", "text": "x"}]}).status_code == 422

    ident = client.post(f"{url}/identify").json()["identify"]
    assert ident["candidates"][0]["id"] == 5
    assert ident["funnel"]["factors"] == ["runout"] and ident["funnel"]["album"] >= 2

    assert client.patch(url, json={"runouts": []}).json()["runouts"] == []
    # and they go with a deleted record
    client.patch(url, json={"runouts": [{"side": "A", "text": "AL 31350-2C PIT"}]})
    client.delete(url)
