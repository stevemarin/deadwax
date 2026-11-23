"""Phase 0 (docs/ROADMAP.md): cost logging, background identification, your own
values and condition, the documentation report, settings."""

import json

import pytest
from fakes import EXTRACTION, ScriptedClaude, _photo

from deadwax.identify import costs


def test_cost_of_a_call():
    usage = {
        "input_tokens": 10_000,
        "output_tokens": 1_000,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
    }
    assert costs.cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.0015)
    assert costs.cost_usd("claude-opus-5-5", usage) == pytest.approx(0.06)
    # Haiku's long-prompt rate past 100K
    long = {**usage, "input_tokens": 150_000}
    assert costs.cost_usd("claude-haiku-5-5", long) == pytest.approx(0.075 + 0.0025)
    # cache reads at a tenth of input
    cached = {**usage, "input_tokens": 0, "cache_read_tokens": 10_000}
    assert costs.cost_usd("claude-haiku-5-5", cached) == pytest.approx(0.0001 + 0.0005)
    assert costs.cost_usd("some-other-model", usage) is None


def test_percentile_nearest_rank():
    assert costs.percentile([], 50) is None
    assert costs.percentile([3, 1, 2], 50) == 2
    assert costs.percentile(list(range(1, 101)), 95) == 95
    assert costs.percentile([5.0], 95) == 5.0


def test_identify_logs_calls_and_cost_report(scripted):
    client, _claude, item_id = scripted(EXTRACTION)
    client.patch(f"/api/items/{item_id}", json={"capture_mode": "quick"})
    ident = client.post(f"/api/items/{item_id}/identify?read=true").json()["identify"]
    assert "calls" not in ident  # logged, not stored on the item

    report = client.get("/api/stats/costs").json()
    assert report["overall"]["records"] == 1 and report["overall"]["calls"] == 1
    # one reading call (7000 in, 900 out) on Haiku; matching and questions are local
    per_call = (7000 * 0.10 + 900 * 0.50) / 1e6
    assert report["overall"]["total_usd"] == pytest.approx(per_call)
    assert report["by_mode"]["quick"]["median_usd"] == pytest.approx(per_call)
    assert set(report["by_stage"]) == {"extract"}

    # identifying again, and answering, cost nothing
    client.post(f"/api/items/{item_id}/identify")
    client.post(f"/api/items/{item_id}/answer", json={"option": 1})
    assert client.get("/api/stats/costs").json()["overall"]["calls"] == 1


def test_cost_log_survives_delete(scripted, tmp_path):
    client, _claude, item_id = scripted(EXTRACTION)
    client.post(f"/api/items/{item_id}/identify?read=true")
    client.delete(f"/api/items/{item_id}")
    assert client.get("/api/stats/costs").json()["overall"]["calls"] == 1


def test_background_identify(scripted):
    client, _claude, item_id = scripted(EXTRACTION)
    item = client.post(f"/api/items/{item_id}/identify?read=true&background=true").json()
    assert item["identify_state"] in ("queued", "running", "done")
    client.app.state.jobs[item_id].result(timeout=30)
    done = client.get(f"/api/items/{item_id}").json()
    assert done["identify_state"] == "done" and done["identify"]["assessment"]["verdict"]

    listed = client.get("/api/items", params={"ids": item_id}).json()
    assert [i["id"] for i in listed] == [item_id]
    summary = listed[0]["identify_summary"]
    assert summary["verdict"] == "pressing" and summary["question"] is True
    assert summary["best"]["id"] in (6, 7)


def test_background_identify_failure_is_recorded(scripted):
    client, _claude, item_id = scripted()  # no scripted responses: the fake raises
    client.post(f"/api/items/{item_id}/identify?read=true&background=true")
    client.app.state.jobs[item_id].result(timeout=30)
    item = client.get(f"/api/items/{item_id}").json()
    # extraction errors become warnings, so the run itself still completes
    assert item["identify_state"] == "done"
    assert any("reading the photos failed" in w for w in item["identify"]["warnings"])
    # a later local match (the add flow's queue sends one) keeps the failure in view
    client.post(f"/api/items/{item_id}/identify")
    again = client.get(f"/api/items/{item_id}").json()["identify"]
    assert any("reading the photos failed" in w for w in again["warnings"])
    assert again["read_error"]


def test_interrupted_background_runs_resume(tmp_path, db, collection_db):
    from fastapi.testclient import TestClient

    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])
    kw = {"data_dir": tmp_path, "discogs_path": path, "web_dist": tmp_path / "nope"}
    client = TestClient(create_app(**kw))
    item = client.post("/api/items").json()
    client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "label_a"},
        files={"file": ("l.jpg", _photo(), "image/jpeg")},
    )
    with collection_db.connect() as con:
        con.execute("UPDATE items SET identify_state='running' WHERE id=?", (item["id"],))
    app = create_app(**kw)  # "restart"
    app.state.jobs[item["id"]].result(timeout=30)
    again = TestClient(app).get(f"/api/items/{item['id']}").json()
    assert again["identify_state"] == "done"


def test_create_with_capture_mode(client):
    item = client.post("/api/items", json={"capture_mode": "quick"}).json()
    assert item["capture_mode"] == "quick"
    assert client.post("/api/items").json()["capture_mode"] is None
    assert client.post("/api/items", json={"capture_mode": "lazy"}).status_code == 422


def test_your_values_and_condition(client):
    item = client.post("/api/items").json()
    url = f"/api/items/{item['id']}"
    out = client.patch(
        url,
        json={
            "purchase_price": 12.5,
            "purchase_date": "2024-03-09",
            "value": 40,
            "media_grade": "VG+",
            "sleeve_grade": "VG",
        },
    ).json()
    assert out["purchase_price"] == 12.5 and out["purchase_date"] == "2024-03-09"
    assert out["value"] == 40 and out["media_grade"] == "VG+" and out["sleeve_grade"] == "VG"
    assert client.patch(url, json={"value": None}).json()["value"] is None
    for bad in ({"media_grade": "Excellent"}, {"value": -1}, {"purchase_date": "soon"}):
        assert client.patch(url, json=bad).status_code == 422, bad


def test_settings(client):
    assert client.get("/api/settings").json() == {"currency": "USD", "countries": ""}
    assert client.patch("/api/settings", json={"currency": "GBP"}).json()["currency"] == "GBP"
    assert client.get("/api/settings").json()["currency"] == "GBP"
    assert client.patch("/api/settings", json={"currency": "pounds"}).status_code == 422


def test_report_pdf(client):
    from test_api import jpeg

    first = client.post("/api/items").json()
    client.post(
        f"/api/items/{first['id']}/photos",
        data={"role": "front"},
        files={"file": ("f.jpg", jpeg(), "image/jpeg")},
    )
    client.patch(
        f"/api/items/{first['id']}", json={"release_id": 1, "value": 30, "media_grade": "NM"}
    )
    client.post("/api/items")  # an unidentified one too
    res = client.get("/api/report.pdf")
    assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF") and len(res.content) > 2000
    assert "attachment" in res.headers["content-disposition"]


def test_enhanced_runout_copy(tmp_path, monkeypatch):
    from PIL import Image

    from deadwax.identify.extract import build_content

    Image.new("RGB", (800, 800), (10, 10, 10)).save(tmp_path / "r.jpg")
    photos = [("runout", tmp_path / "r.jpg")]
    labels = {"runout": "runout"}
    plain = build_content(photos, labels)
    monkeypatch.setenv("DEADWAX_RUNOUT_ENHANCE", "1")
    enhanced = build_content(photos, labels)
    images = lambda c: sum(1 for b in c if b["type"] == "image")
    assert images(plain) == 1 and images(enhanced) == 2
    assert any("contrast-enhanced copy" in b.get("text", "") for b in enhanced)


@pytest.fixture
def scripted(tmp_path, db):
    from fastapi.testclient import TestClient

    from deadwax.api.app import create_app

    path = db.execute("PRAGMA database_list").fetchone()[2]

    def make(*responses):
        claude = ScriptedClaude(*responses)
        app = create_app(
            data_dir=tmp_path,
            discogs_path=type(tmp_path)(path),
            web_dist=tmp_path / "nope",
            claude_client=claude,
        )
        client = TestClient(app)
        client.put("/api/me/consent", json={"ai": True})
        item = client.post("/api/items").json()
        client.post(
            f"/api/items/{item['id']}/photos",
            data={"role": "label_a"},
            files={"file": ("l.jpg", _photo(), "image/jpeg")},
        )
        return client, claude, item["id"]

    return make


@pytest.fixture
def client(tmp_path, db):
    from fastapi.testclient import TestClient

    from deadwax.api.app import create_app

    path = db.execute("PRAGMA database_list").fetchone()[2]
    return TestClient(
        create_app(data_dir=tmp_path, discogs_path=type(tmp_path)(path), web_dist=tmp_path / "x")
    )


# -- runout sides, crops, group photos ------------------------------------------


def _upload(client, item_id, role, img=None):
    from test_api import jpeg

    return client.post(
        f"/api/items/{item_id}/photos",
        data={"role": role},
        files={"file": ("p.jpg", img or jpeg(), "image/jpeg")},
    ).json()


def test_runout_sides_hold_several_photos(client):
    """Dead wax takes several shots per side (different light, each part of the band);
    a label is one photo, a retake replaces it."""
    item = client.post("/api/items").json()
    a1 = _upload(client, item["id"], "runout_a")
    a2 = _upload(client, item["id"], "runout_a")
    b = _upload(client, item["id"], "runout_b")
    l1 = _upload(client, item["id"], "label_a")
    l2 = _upload(client, item["id"], "label_a")  # retake replaces
    photos = client.get(f"/api/items/{item['id']}").json()["photos"]
    assert {p["id"] for p in photos} == {a1["id"], a2["id"], b["id"], l2["id"]}
    assert l1["id"] != l2["id"]
    # plain "runout" is gone
    bad = client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "runout"},
        files={"file": ("p.jpg", _photo(), "image/jpeg")},
    )
    assert bad.status_code == 422


def test_retag_photo_moves_the_old_holder_to_other(client):
    item = client.post("/api/items").json()
    a = _upload(client, item["id"], "label_a")
    b = _upload(client, item["id"], "label_b")
    assert client.patch(f"/api/photos/{b['id']}", json={"role": "label_a"}).json()["role"] == (
        "label_a"
    )
    roles = {p["id"]: p["role"] for p in client.get(f"/api/items/{item['id']}").json()["photos"]}
    assert roles == {b["id"]: "label_a", a["id"]: "other"}
    assert client.patch(f"/api/photos/{a['id']}", json={"role": "selfie"}).status_code == 422
    assert client.patch("/api/photos/nope", json={"role": "other"}).status_code == 404


def test_crop_keeps_the_original(client, tmp_path):
    from PIL import Image

    item = client.post("/api/items").json()
    photo = _upload(client, item["id"], "front")  # 900 x 1200 after EXIF rotation
    assert photo["crop"] is None and photo["display"] == photo["url"]
    out = client.put(
        f"/api/photos/{photo['id']}/crop",
        json={"x0": 0.25, "y0": 0.5, "x1": 0.75, "y1": 1.0, "kind": "cover"},
    ).json()
    assert out["crop"]["source"] == "user" and out["crop"]["kind"] == "cover"
    assert out["crop_locked"] and out["display"] == out["crop_url"]
    d = tmp_path / "photos" / item["id"]
    with Image.open(d / f"{photo['id']}_crop.jpg") as c:
        assert c.size == (450, 600)
    with Image.open(d / f"{photo['id']}.jpg") as o:
        assert o.size == (900, 1200)  # original untouched
    assert out["thumb"] != photo["thumb"]  # versioned, so caches refresh

    cleared = client.delete(f"/api/photos/{photo['id']}/crop").json()
    assert cleared["crop"] is None and cleared["crop_locked"]
    assert not (d / f"{photo['id']}_crop.jpg").exists()
    tiny = {"x0": 0.5, "y0": 0.5, "x1": 0.51, "y1": 0.9}
    assert client.put(f"/api/photos/{photo['id']}/crop", json=tiny).status_code == 422
    # deleting the photo removes the crop file too
    client.put(f"/api/photos/{photo['id']}/crop", json={"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5})
    client.delete(f"/api/photos/{photo['id']}")
    assert not (d / f"{photo['id']}_crop.jpg").exists()


def test_extraction_suggests_crops(scripted):
    client, _claude, item_id = scripted(
        EXTRACTION
        | {
            "crops": [
                {"photo": 1, "kind": "label", "x0": 0.2, "y0": 0.2, "x1": 0.8, "y1": 0.8},
                {"photo": 9, "kind": "label", "x0": 0.2, "y0": 0.2, "x1": 0.8, "y1": 0.8},
            ]
        },
    )
    item = client.post(f"/api/items/{item_id}/identify?read=true").json()
    crop = item["photos"][0]["crop"]
    assert crop["source"] == "auto" and crop["kind"] == "label" and crop["x0"] == 0.2


def test_suggestions_never_replace_your_crop(scripted):
    sugg = {"crops": [{"photo": 1, "kind": "label", "x0": 0.2, "y0": 0.2, "x1": 0.8, "y1": 0.8}]}
    client, _claude, item_id = scripted(EXTRACTION | sugg)
    pid = client.get(f"/api/items/{item_id}").json()["photos"][0]["id"]
    client.put(f"/api/photos/{pid}/crop", json={"x0": 0.1, "y0": 0.1, "x1": 0.6, "y1": 0.6})
    item = client.post(f"/api/items/{item_id}/identify?read=true").json()
    assert item["photos"][0]["crop"]["x0"] == 0.1


def test_group_photo_without_claude(client):
    from test_api import jpeg

    res = client.post(
        "/api/groups", files={"file": ("g.jpg", jpeg(2000, 1000), "image/jpeg")}
    ).json()
    assert res["records"] == [] and "by hand" in res["warning"]
    assert client.get(f"/api/groups/{res['id']}").json()["id"] == res["id"]
    boxes = [
        {"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5, "kind": "cover"},
        {"x0": 0.5, "y0": 0.5, "x1": 1, "y1": 1, "kind": "label"},
    ]
    items = client.post(f"/api/groups/{res['id']}/items", json={"boxes": boxes}).json()
    assert len(items) == 2
    assert [i["photos"][0]["role"] for i in items] == ["front", "label_a"]
    assert all(i["capture_mode"] == "quick" and i["status"] == "draft" for i in items)
    # 1000 x 2000 after EXIF rotation -> each quarter is 500 x 1000
    assert (items[0]["photos"][0]["width"], items[0]["photos"][0]["height"]) == (500, 1000)
    assert client.get("/api/groups/zzz-bad").status_code == 404


def test_group_photo_finds_records(scripted, monkeypatch):
    """When finding records on the photo isn't sure, Claude finds them."""
    from deadwax.identify import segment

    monkeypatch.setattr(segment, "find", lambda path, want=None: segment.Found([], False, "cover"))
    found = {
        "records": [
            {
                "kind": "cover",
                "x0": 0.0,
                "y0": 0.0,
                "x1": 0.5,
                "y1": 1.0,
                "artist": "A",
                "title": "T",
            },
            {
                "kind": "cover",
                "x0": 0.01,
                "y0": 0.0,
                "x1": 0.5,
                "y1": 1.0,
                "artist": None,
                "title": None,
            },
            {
                "kind": "label",
                "x0": 0.9,
                "y0": 0.9,
                "x1": 0.91,
                "y1": 0.91,
                "artist": None,
                "title": None,
            },
            {
                "kind": "label",
                "x1": 0.5,
                "y1": 0.0,
                "x0": 1.0,
                "y0": 1.0,
                "artist": None,
                "title": None,
            },
        ]
    }
    client, claude, _ = scripted(found)
    client.put("/api/me/consent", json={"ai": True})
    res = client.post("/api/groups", files={"file": ("g.jpg", _photo(), "image/jpeg")}).json()
    # duplicate and sliver dropped; reversed corners put in order
    assert [(r["kind"], r["x0"], r["x1"]) for r in res["records"]] == [
        ("cover", 0.0, 0.5),
        ("label", 0.5, 1.0),
    ]
    assert res["warning"] is None and len(claude.requests) == 1
    report = client.get("/api/stats/costs").json()
    assert report["by_stage"]["detect"]["calls"] == 1
    assert report["overall"]["records"] == 0  # a group photo isn't a record
