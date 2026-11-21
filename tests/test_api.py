import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture
def client(tmp_path, db):
    from vinyl.api.app import create_app
    # `db` fixture is the built fixture Discogs DB; find its path
    path = db.execute("PRAGMA database_list").fetchone()[2]
    app = create_app(data_dir=tmp_path, discogs_path=type(tmp_path)(path),
                     web_dist=tmp_path / "nope")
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

    r = client.post(f"/api/items/{item['id']}/photos", data={"role": "front"},
                    files={"file": ("a.jpg", jpeg(exif_gps=True), "image/jpeg")})
    assert r.status_code == 201, r.text
    photo = r.json()
    assert (photo["width"], photo["height"]) == (900, 1200)  # EXIF rotation applied

    saved = Image.open(tmp_path / "photos" / item["id"] / f"{photo['id']}.jpg")
    assert not saved.getexif()  # metadata (incl. GPS) stripped
    assert client.get(photo["thumb"]).status_code == 200

    # same single role replaces; 'other' accumulates
    client.post(f"/api/items/{item['id']}/photos", data={"role": "front"},
                files={"file": ("b.jpg", jpeg(), "image/jpeg")})
    for _ in range(2):
        client.post(f"/api/items/{item['id']}/photos", data={"role": "other"},
                    files={"file": ("c.jpg", jpeg(), "image/jpeg")})
    roles = sorted(p["role"] for p in client.get(f"/api/items/{item['id']}").json()["photos"])
    assert roles == ["front", "other", "other"]

    listed = client.get("/api/items").json()
    assert listed[0]["photo_count"] == 3 and listed[0]["cover_thumb"].endswith("_thumb.jpg")

    assert client.delete(f"/api/items/{item['id']}").status_code == 204
    assert client.get(f"/api/items/{item['id']}").status_code == 404
    assert not (tmp_path / "photos" / item["id"]).exists()


def test_rejects_bad_uploads(client):
    item = client.post("/api/items").json()
    bad_role = client.post(f"/api/items/{item['id']}/photos", data={"role": "selfie"},
                           files={"file": ("a.jpg", jpeg(), "image/jpeg")})
    assert bad_role.status_code == 422
    junk = client.post(f"/api/items/{item['id']}/photos", data={"role": "front"},
                       files={"file": ("a.jpg", b"not an image", "image/jpeg")})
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
    assert (done["artist"], done["title"], done["catno"], done["year"]) == \
        ("The Persuader", "Stockholm", "SK032", 1999)

    rel = client.get("/api/releases/3").json()
    assert rel["tracks"][1]["position"] == "A1a"
    assert {i["type"] for i in rel["identifiers"]} == {"Barcode", "Matrix / Runout"}


def test_search_without_db(tmp_path):
    from vinyl.api.app import create_app
    c = TestClient(create_app(data_dir=tmp_path, discogs_path=tmp_path / "missing.sqlite",
                              web_dist=tmp_path / "nope"))
    assert c.get("/api/health").json()["discogs_db"] is False
    assert c.get("/api/search", params={"q": "x"}).status_code == 503


def test_identify_from_barcode_photo(client, tmp_path):
    from test_identify import barcode_photo
    barcode_photo(tmp_path / "back.jpg")
    item = client.post("/api/items").json()
    with open(tmp_path / "back.jpg", "rb") as fh:
        client.post(f"/api/items/{item['id']}/photos", data={"role": "back"},
                    files={"file": ("b.jpg", fh, "image/jpeg")})
    out = client.post(f"/api/items/{item['id']}/identify").json()
    ident = out["identify"]
    assert ident["barcodes"][0]["text"] == "0074643135016"
    assert ident["candidates"][0]["id"] == 3
    assert ident["extraction"] is None and any("ANTHROPIC_API_KEY" in w for w in ident["warnings"])
    # stored: a fresh GET returns the same result without re-running
    assert client.get(f"/api/items/{item['id']}").json()["identify"]["candidates"][0]["id"] == 3


def test_identify_needs_photos(client):
    item = client.post("/api/items").json()
    assert client.post(f"/api/items/{item['id']}/identify").status_code == 422
