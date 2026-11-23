"""The add flow's model budget: covers (fronts + backs) are read once, for the whole
batch, in one request; everything after that — identifying, questions, runout
suggestions — runs on the Discogs data without calling Claude."""

import pytest
from fakes import EXTRACTION, ScriptedClaude
from fastapi.testclient import TestClient
from test_api import jpeg

EMPTY = {k: ([] if isinstance(v, list) else None) for k, v in EXTRACTION.items()} | {
    "notes": "",
    "mono_stereo": "unknown",
    "cover_guess": {"artist": "The Larks", "title": "Sea Songs"},
}


@pytest.fixture
def app_with(tmp_path, db):
    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])

    def make(*responses):
        claude = ScriptedClaude(*responses)
        app = create_app(
            data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "nope", claude_client=claude
        )
        c = TestClient(app)
        c.put("/api/me/consent", json={"ai": True})
        return c, claude

    return make


def group(c) -> str:
    res = c.post(
        "/api/groups?find=false", files={"file": ("g.jpg", jpeg(2000, 1000), "image/jpeg")}
    )
    return res.json()["id"]


BOXES = [
    {"x0": 0, "y0": 0, "x1": 1, "y1": 0.5, "kind": "cover"},
    {"x0": 0, "y0": 0.5, "x1": 1, "y1": 1, "kind": "cover"},
]


def add_batch(c, claude):
    fronts, backs = group(c), group(c)
    items = c.post(
        f"/api/groups/{fronts}/items",
        json={"boxes": BOXES, "back_group": backs, "back_boxes": [BOXES[0], None], "read": True},
    ).json()
    for i in items:
        c.app.state.jobs[i["id"]].result(timeout=30)
    return [c.get(f"/api/items/{i['id']}").json() for i in items]


def test_one_request_reads_the_whole_batch(app_with):
    batch = {"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]}
    c, claude = app_with(batch)
    first, second = add_batch(c, claude)

    assert len(claude.requests) == 1
    captions = [
        b["text"] for b in claude.requests[0]["messages"][0]["content"] if b["type"] == "text"
    ]
    assert captions[:3] == [
        "Record 1, photo 1: front cover",
        "Record 1, photo 2: back cover",
        "Record 2, photo 1: front cover",
    ]
    assert [p["role"] for p in first["photos"]] == ["front", "back"]
    assert [p["role"] for p in second["photos"]] == ["front"]  # no back box for it

    assert first["identify"]["covers"]["status"] == "found"
    listed = c.get("/api/items", params={"ids": first["id"]}).json()[0]
    assert listed["identify_summary"]["covers"]["status"] == "found"  # for the add screen
    # no text on the second one's cover: ask for its label; the guess is only a guess
    covers = second["identify"]["covers"]
    assert covers == {
        "status": "needs_label",
        "guess": {"artist": "The Larks", "title": "Sea Songs"},
    }
    assert second["identify"]["candidates"] == []

    # the request's cost is shared between the records it read
    report = c.get("/api/stats/costs").json()
    assert report["overall"]["records"] == 2
    assert report["overall"]["total_usd"] == pytest.approx((7000 * 0.10 + 900 * 0.50) / 1e6)


def test_after_reading_nothing_calls_claude(app_with):
    c, claude = app_with({"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]})
    first, _ = add_batch(c, claude)
    url = f"/api/items/{first['id']}"

    # pressings 6 and 7 differ by label colour: asked from the data
    ident = first["identify"]
    assert ident["assessment"]["verdict"] == "pressing"
    q = ident["narrow"]["question"]
    assert q["key"] == "label_colour"
    pick = next(i for i, o in enumerate(q["options"]) if o["label"] == "black/yellow")
    narrowed = c.post(f"{url}/answer", json={"option": pick}).json()
    assert narrowed["identify"]["narrow"]["choice"] == 6
    chosen = c.patch(url, json={"release_id": 6}).json()
    assert "Chosen after you answered 1 question" in chosen["match_basis"]

    # typing runouts and identifying again: local
    c.patch(url, json={"runouts": [{"side": "A", "text": "XYZ 1"}]})
    again = c.post(f"{url}/identify").json()["identify"]
    assert again["extraction"]["artist"] == "The Larks"  # the reading is kept
    assert len(claude.requests) == 1


def test_label_photo_for_a_textless_cover_is_read(app_with):
    c, claude = app_with(
        {"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]}, EXTRACTION
    )
    _, second = add_batch(c, claude)
    url = f"/api/items/{second['id']}"
    c.post(
        f"{url}/photos", data={"role": "label_a"}, files={"file": ("l.jpg", jpeg(), "image/jpeg")}
    )
    out = c.post(f"{url}/identify?read=true").json()["identify"]
    assert len(claude.requests) == 2
    assert out["covers"]["status"] == "found" and out["candidates"]


def test_runout_suggestions(app_with):
    c, claude = app_with({"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]})
    first, second = add_batch(c, claude)
    assert c.get(f"/api/items/{second['id']}/runout-suggestions", params={"text": "x"}).json() == {
        "ready": False,
        "suggestions": [],
    }
    res = c.get(f"/api/items/{first['id']}/runout-suggestions", params={"text": "x", "side": "A"})
    assert res.json()["ready"] is True
    assert (
        c.get(f"/api/items/{first['id']}/runout-suggestions", params={"side": "Q"}).status_code
        == 422
    )


def test_labels_photographed_with_the_covers_are_read_in_the_same_request(app_with):
    """Fronts, backs, then the records' labels laid out the same way: each record gets
    four cut-outs, all read in one request."""
    batch = {"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]}
    c, claude = app_with(batch)
    fronts, backs, labels_a, labels_b = group(c), group(c), group(c), group(c)
    items = c.post(
        f"/api/groups/{fronts}/items",
        json={
            "boxes": BOXES,
            "back_group": backs,
            "back_boxes": BOXES,
            "label_group": labels_a,
            "label_boxes": [BOXES[0], None],  # the second record's disc wasn't there
            "label_b_group": labels_b,
            "label_b_boxes": [BOXES[0], None],
            "read": True,
        },
    ).json()
    for i in items:
        c.app.state.jobs[i["id"]].result(timeout=30)
    first, second = (c.get(f"/api/items/{i['id']}").json() for i in items)
    assert [p["role"] for p in first["photos"]] == ["front", "back", "label_a", "label_b"]
    assert [p["role"] for p in second["photos"]] == ["front", "back"]
    assert len(claude.requests) == 1
    captions = [
        b["text"] for b in claude.requests[0]["messages"][0]["content"] if b["type"] == "text"
    ]
    assert captions[:4] == [
        "Record 1, photo 1: front cover",
        "Record 1, photo 2: back cover",
        "Record 1, photo 3: record label, side A",
        "Record 1, photo 4: record label, side B",
    ]


GREATEST_HITS = {
    **EXTRACTION,
    "artist": "Simon & Garfunkel",
    "title": "Greatest Hits",
    "labels": [{"name": "Columbia", "catno": "JC 31350"}],
    "catalog_numbers": ["JC 31350"],
    "mono_stereo": "unknown",
    "disc_count": None,
}


def test_runout_question_first_saves_the_runout_and_can_be_undone(app_with):
    """Pressings 3 and 5 differ only by runout: you're asked which one the runout
    starts with (no typing), the runout you pick is saved on the record, and the answer
    can be taken back."""
    c, claude = app_with({"records": [{"record": 1, **GREATEST_HITS}, {"record": 2, **EMPTY}]})
    first, _ = add_batch(c, claude)
    url = f"/api/items/{first['id']}"
    q = first["identify"]["narrow"]["question"]
    assert q["key"] == "matrix:A" and q["hint"]
    assert [o["label"] for o in q["options"]] == ["AL 31350-1A", "AL 31350-2C", "None of these"]

    pick = c.post(f"{url}/answer", json={"option": 1}).json()
    assert pick["identify"]["narrow"]["choice"] == 5
    assert pick["runouts"] == [{"side": "A", "text": "AL 31350-2C"}]
    # identifying again scores the picked runout like a typed one
    again = c.post(f"{url}/identify").json()["identify"]
    assert again["candidates"][0]["id"] == 5

    c.patch(url, json={"runouts": []})  # back to before the re-identify, for the undo below
    c.post(f"{url}/identify")
    c.post(f"{url}/answer", json={"option": 1})
    undone = c.post(f"{url}/answer", json={"undo": True}).json()
    narrow = undone["identify"]["narrow"]
    assert narrow["choice"] is None and narrow["answers"] == []
    assert narrow["question"]["key"] == "matrix:A" and narrow["candidate_ids"] == [3, 5]
    assert undone["runouts"] == []
    assert c.post(f"{url}/answer", json={"undo": True}).status_code == 409
    assert len(claude.requests) == 1  # all of it local


def test_extras_are_kept_but_never_read(app_with):
    """Dead wax (several per side), inner sleeves and inserts are stored with the record
    for refining; reading again sends only the covers and labels, and a record with
    nothing but extras isn't sent at all (docs/plan-covers-first-2026-11-22.md)."""
    c, claude = app_with(
        {"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]}, EXTRACTION
    )
    first, _ = add_batch(c, claude)
    url = f"/api/items/{first['id']}"
    for role in ("runout_a", "runout_a", "inner", "insert"):
        c.post(
            f"{url}/photos", data={"role": role}, files={"file": ("x.jpg", jpeg(), "image/jpeg")}
        )
    roles = [p["role"] for p in c.get(url).json()["photos"]]
    assert roles.count("runout_a") == 2  # several per side
    assert {"front", "back", "inner", "insert"} <= set(roles)

    c.post(f"{url}/identify?read=true")
    assert len(claude.requests) == 2
    captions = [
        b["text"]
        for b in claude.requests[1]["messages"][0]["content"]
        if b["type"] == "text" and b["text"].startswith("Photo")
    ]
    assert captions == ["Photo 1: front cover", "Photo 2: back cover"]
    read = c.get(url).json()["identify"]["extraction"]["_read"]["photo_ids"]
    assert len(read) == 2  # the extras don't count as read

    bare = c.post("/api/items").json()
    c.post(
        f"/api/items/{bare['id']}/photos",
        data={"role": "runout_a"},
        files={"file": ("r.jpg", jpeg(), "image/jpeg")},
    )
    c.post(f"/api/items/{bare['id']}/identify?read=true")
    assert len(claude.requests) == 2  # nothing readable: no request


def test_read_later_reads_the_batch_once_with_labels_added_after(app_with):
    """The add flow makes the records, the phone adds what each is missing (a label),
    then asks for one read of the whole batch: nothing is read before that."""
    batch = {"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]}
    c, claude = app_with(batch)
    items = c.post(
        f"/api/groups/{group(c)}/items", json={"boxes": BOXES, "read_later": True}
    ).json()
    assert [i["identify_state"] for i in items] == ["waiting", "waiting"]
    ids = [i["id"] for i in items]
    c.post(
        f"/api/items/{ids[1]}/photos",
        data={"role": "label_a"},
        files={"file": ("l.jpg", jpeg(), "image/jpeg")},
    )
    assert claude.requests == []  # nothing read while the batch is being added

    c.post("/api/items/read", json={"ids": ids})
    for i in ids:
        c.app.state.jobs[i].result(timeout=30)
    assert len(claude.requests) == 1  # one request for the batch
    sent = [b for b in claude.requests[0]["messages"][0]["content"] if b["type"] == "text"]
    assert any("Record 2, photo 2" in b["text"] for b in sent)  # the label added after
    done = [c.get(f"/api/items/{i}").json() for i in ids]
    assert [d["identify_state"] for d in done] == ["done", "done"]
    assert done[0]["identify"]["extraction"]["artist"] == "The Larks"


def test_a_batch_left_waiting_is_read_anyway(app_with, monkeypatch):
    """The phone closed mid-batch: the records are read on the server after a while."""
    import deadwax.api.app as app_module

    batch = {"records": [{"record": 1, **EXTRACTION}, {"record": 2, **EMPTY}]}
    c, claude = app_with(batch)
    items = c.post(
        f"/api/groups/{group(c)}/items", json={"boxes": BOXES, "read_later": True}
    ).json()
    monkeypatch.setattr(app_module, "READ_LATER_S", -1)  # "a while" has passed
    c2, claude2 = app_with(batch)  # a restart reads what's been waiting
    for i in items:
        c2.app.state.jobs[i["id"]].result(timeout=30)
    assert claude.requests == [] and len(claude2.requests) == 1
    done = [c2.get(f"/api/items/{i['id']}").json() for i in items]
    assert [d["identify_state"] for d in done] == ["done", "done"]
    assert done[0]["identify"]["extraction"]["artist"] == "The Larks"


def test_reading_someone_elses_batch_is_not_found(app_with):
    c, _ = app_with()
    assert c.post("/api/items/read", json={"ids": ["nope"]}).status_code == 404
