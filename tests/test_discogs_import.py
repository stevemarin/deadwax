"""Discogs import (Phase 1): link an account by OAuth, import the collection and
wantlist, check imported records against photos, match identifications against the
wantlist. Discogs itself is a fake (httpx.MockTransport)."""

import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from fakes import EXTRACTION, ScriptedClaude, _photo

from deadwax.api import discogs_account as dga

COLLECTION = [
    [  # page 1
        {
            "id": 1,
            "instance_id": 101,
            "rating": 0,
            "date_added": "2019-05-03T12:00:00-07:00",
            "basic_information": {"id": 1, "title": "Stockholm", "artists": [{"name": "X"}]},
        },
        {  # newer than the local dump: falls back to what Discogs sends
            "id": 999999,
            "instance_id": 102,
            "rating": 4,
            "basic_information": {
                "id": 999999,
                "master_id": 77,
                "title": "Brand New Album",
                "year": 2026,
                "artists": [{"name": "Some Band", "join": ""}],
                "labels": [{"name": "New Label", "catno": "NEW 1"}],
            },
        },
    ],
    [  # page 2
        {"id": 3, "instance_id": 103, "rating": 0, "basic_information": {"id": 3, "title": "GH"}},
    ],
]
WANTS = [
    {
        "id": 3,
        "date_added": "2020-01-01T00:00:00+00:00",
        "basic_information": {"id": 3, "title": "GH"},
    },
    {"id": 6, "basic_information": {"id": 6, "title": "Sea Songs", "master_id": 6000}},
]


class FakeDiscogs:
    """Just enough of api.discogs.com, checking the OAuth headers it receives."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.collection = COLLECTION
        self.wants = WANTS

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        auth = req.headers.get("authorization", "")
        assert 'oauth_consumer_key="ck"' in auth and "oauth_signature=" in auth
        assert req.headers["user-agent"] == dga.USER_AGENT
        path, qs = req.url.path, parse_qs(req.url.query.decode())
        if path == "/oauth/request_token":
            assert "oauth_callback=" in auth
            return httpx.Response(200, text="oauth_token=rt&oauth_token_secret=rts")
        if path == "/oauth/access_token":
            assert 'oauth_token="rt"' in auth and 'oauth_verifier="ver"' in auth
            return httpx.Response(200, text="oauth_token=at&oauth_token_secret=ats")
        assert 'oauth_token="at"' in auth  # everything else uses the user's token
        if path == "/oauth/identity":
            return httpx.Response(200, json={"username": "digger"})
        page = int(qs.get("page", ["1"])[0])
        if path == "/users/digger/collection/folders/0/releases":
            pages = len(self.collection)
            items = sum(len(p) for p in self.collection)
            return httpx.Response(
                200,
                json={
                    "pagination": {"page": page, "pages": pages, "items": items},
                    "releases": self.collection[page - 1],
                },
                headers={"X-Discogs-Ratelimit-Remaining": "55"},
            )
        if path == "/users/digger/wants":
            return httpx.Response(
                200,
                json={"pagination": {"pages": 1, "items": len(self.wants)}, "wants": self.wants},
            )
        return httpx.Response(404)


@pytest.fixture
def setup(tmp_path, db, monkeypatch):
    from deadwax.api.app import create_app

    monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "ck")
    monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "cs")
    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])
    fake = FakeDiscogs()

    def make(*claude_responses):
        app = create_app(
            data_dir=tmp_path,
            discogs_path=path,
            web_dist=tmp_path / "nope",
            claude_client=ScriptedClaude(*claude_responses),
            discogs_transport=httpx.MockTransport(fake),
        )
        return app, TestClient(app)

    return make, fake


def connect(app, c):
    start = c.post("/api/discogs/connect").json()
    url = urlsplit(start["authorize_url"])
    assert url.netloc == "www.discogs.com" and parse_qs(url.query)["oauth_token"] == ["rt"]
    res = c.get(
        "/api/discogs/callback",
        params={"oauth_token": "rt", "oauth_verifier": "ver"},
        follow_redirects=False,
    )
    assert res.status_code == 303 and res.headers["location"] == "/settings?discogs=linked"
    app.state.imports[app.state.owner["id"]].result(timeout=30)


def test_not_configured(tmp_path, db):
    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])
    c = TestClient(create_app(data_dir=tmp_path, discogs_path=path, web_dist=tmp_path / "x"))
    assert c.get("/api/discogs").json() == {"configured": False, "link": None, "wants": 0}
    assert c.post("/api/discogs/connect").status_code == 503
    assert c.post("/api/discogs/import").status_code == 409


def test_link_and_import(setup, collection_db):
    make, _fake = setup
    app, c = make()
    connect(app, c)

    status = c.get("/api/discogs").json()
    assert status["link"]["username"] == "digger" and status["link"]["import_state"] == "done"
    progress = status["link"]["import_progress"]["collection"]
    assert progress == {"done": 3, "total": 3, "added": 3, "skipped": 0}
    assert status["wants"] == 2

    items = {i["release_id"]: i for i in c.get("/api/items").json()}
    assert set(items) == {1, 3, 999999}
    assert all(i["status"] == "confirmed" and i["source"] == "discogs" for i in items.values())
    assert all(i["verified_at"] is None for i in items.values())  # not checked against photos
    assert items[1]["title"] == "Stockholm" and items[1]["catno"]  # from the local dump
    new = items[999999]  # not in the dump: Discogs' summary
    assert (new["artist"], new["title"], new["catno"], new["rating"]) == (
        "Some Band",
        "Brand New Album",
        "NEW 1",
        4,
    )
    assert items[1]["created_at"] < items[3]["created_at"]  # Discogs' date_added
    assert "not checked against photos" in items[1]["match_basis"]

    # tokens are stored encrypted, never as given
    with collection_db.connect() as con:
        row = con.execute("SELECT token_enc, secret_enc FROM discogs_links").fetchone()
    assert "at" != row["token_enc"] and "ats" not in row["secret_enc"]
    assert "token" not in json.dumps(status)


def test_reimport_skips_existing_and_deleted(setup):
    make, fake = setup
    app, c = make()
    connect(app, c)
    first = {i["release_id"]: i["id"] for i in c.get("/api/items").json()}
    c.delete(f"/api/items/{first[3]}")  # deleted on purpose: mustn't come back
    fake.collection = [*COLLECTION, [{"id": 5, "instance_id": 105, "basic_information": {"id": 5}}]]
    fake.wants = WANTS[:1]  # removed from the wantlist on Discogs

    c.post("/api/discogs/import")
    app.state.imports[app.state.owner["id"]].result(timeout=30)
    progress = c.get("/api/discogs").json()["link"]["import_progress"]["collection"]
    assert progress["added"] == 1 and progress["skipped"] == 3
    assert sorted(i["release_id"] for i in c.get("/api/items").json()) == [1, 5, 999999]
    assert [w["release_id"] for w in c.get("/api/wants").json()] == [3]


def test_callback_is_checked(setup):
    make, _fake = setup
    _app, c = make()
    c.post("/api/discogs/connect")
    for params in (
        {"oauth_token": "someone-elses", "oauth_verifier": "ver"},
        {"denied": "rt"},
        {"oauth_token": "rt"},
    ):
        res = c.get("/api/discogs/callback", params=params, follow_redirects=False)
        assert res.headers["location"] == "/settings?discogs=cancelled", params
    assert c.get("/api/discogs").json()["link"] is None


def test_wantlist_matches(setup):
    make, _fake = setup
    app, c = make()
    connect(app, c)
    owned = {i["release_id"]: i["id"] for i in c.get("/api/items").json()}
    # this exact release is on the wantlist
    assert c.get(f"/api/items/{owned[3]}").json()["wantlist"]["match"] == "release"
    # another pressing of a wanted album (release 5 shares release 3's master)
    other = c.post("/api/items").json()
    got = c.patch(f"/api/items/{other['id']}", json={"release_id": 5}).json()
    assert got["wantlist"]["match"] == "master" and got["wantlist"]["want"]["release_id"] == 3
    # unrelated
    assert c.get(f"/api/items/{owned[1]}").json()["wantlist"] is None


def test_photos_confirm_or_correct_an_import(setup):
    make, _fake = setup
    app, c = make(EXTRACTION)
    c.put("/api/me/consent", json={"ai": True})
    connect(app, c)
    imported = {i["release_id"]: i["id"] for i in c.get("/api/items").json()}
    item_id = imported[3]
    c.post(
        f"/api/items/{item_id}/photos",
        data={"role": "label_a"},
        files={"file": ("l.jpg", _photo(), "image/jpeg")},
    )
    c.post(f"/api/items/{item_id}/identify?read=true")
    # the photos say it's a different pressing than Discogs had
    got = c.patch(f"/api/items/{item_id}", json={"release_id": 7}).json()
    assert got["audit_result"] == "corrected" and got["verified_at"]
    assert got["discogs_release_id"] == 3 and got["release_id"] == 7

    # choosing without photos (a search) doesn't count as checked
    other = imported[1]
    got = c.patch(f"/api/items/{other}", json={"release_id": 1}).json()
    assert got["verified_at"] is None


def test_unlink_and_account_deletion(setup):
    make, _fake = setup
    app, c = make()
    connect(app, c)
    assert c.delete("/api/discogs").status_code == 204
    assert c.get("/api/discogs").json()["link"] is None
    assert len(c.get("/api/items").json()) == 3  # imported records stay
    assert len(c.get("/api/wants").json()) == 2

    app.state.links.delete_user(app.state.owner["id"])  # what account deletion does
    assert c.get("/api/wants").json() == []


def test_summary_of_an_entry():
    s = dga.summary(
        {
            "id": 9,
            "basic_information": {
                "id": 9,
                "artists": [{"name": "Simon", "join": "&"}, {"name": "Garfunkel", "join": ""}],
                "labels": [{"name": "Columbia", "catno": "KCS 9914"}],
                "year": 1970,
                "master_id": 0,
            },
        }
    )
    assert (s.artist, s.label, s.catno, s.year, s.master_id) == (
        "Simon & Garfunkel",
        "Columbia",
        "KCS 9914",
        1970,
        None,
    )


def test_rate_limited_requests_back_off():
    calls, sleeps = [], []

    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(
            200, json={"username": "u"}, headers={"X-Discogs-Ratelimit-Remaining": "2"}
        )

    api = dga.DiscogsAPI(
        "ck", "cs", "t", "s", transport=httpx.MockTransport(handler), sleep=sleeps.append
    )
    assert api.username() == "u"
    assert len(calls) == 2 and len(sleeps) == 2  # backed off after 429, slowed when nearly out
