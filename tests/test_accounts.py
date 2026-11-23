"""Accounts (Phase 1): email sign-in by link or code, sessions, and every user seeing
only their own collection."""

import re

import pytest
from fastapi.testclient import TestClient
from test_api import jpeg

from deadwax.api import accounts as A
from deadwax.api.mail import MemoryMailer


@pytest.fixture
def make_app(tmp_path, db):
    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])

    def make(auth=True, owner_email="me@example.com"):
        mailer = MemoryMailer()
        app = create_app(
            data_dir=tmp_path,
            discogs_path=path,
            web_dist=tmp_path / "nope",
            auth=auth,
            owner_email=owner_email,
            mailer=mailer,
        )
        return app, mailer

    return make


def _last_email(mailer):
    text = mailer.sent[-1].text
    token = re.search(r"token=([\w-]+)", text).group(1)
    code = re.search(r"code in the app: (\d{6})", text).group(1)
    return token, code


def sign_in(app, mailer, email) -> TestClient:
    c = TestClient(app, base_url="https://testserver")
    assert c.post("/api/auth/request", json={"email": email}).status_code == 202
    token, _ = _last_email(mailer)
    assert c.post("/api/auth/verify", json={"token": token}).status_code == 200
    return c


def test_sign_in_with_link(make_app):
    app, mailer = make_app()
    c = TestClient(app, base_url="https://testserver")
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/items").status_code == 401
    assert c.get("/api/health").status_code == 200  # public

    c.post("/api/auth/request", json={"email": "  New@Example.com "})
    assert mailer.sent[-1].to == "new@example.com"
    token, code = _last_email(mailer)
    assert code in mailer.sent[-1].subject
    res = c.post("/api/auth/verify", json={"token": token})
    assert res.status_code == 200 and res.json()["email"] == "new@example.com"
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie
    assert c.get("/api/me").json()["auth_required"] is True
    assert c.get("/api/items").json() == []

    # a link works once
    other = TestClient(app, base_url="https://testserver")
    assert other.post("/api/auth/verify", json={"token": token}).status_code == 401


def test_sign_in_with_code(make_app):
    """The code is what signs in an iPhone home-screen app (it doesn't share Safari's cookies)."""
    app, mailer = make_app()
    c = TestClient(app, base_url="https://testserver")
    c.post("/api/auth/request", json={"email": "a@example.com"})
    _, code = _last_email(mailer)
    wrong = "000000" if code != "000000" else "111111"
    assert (
        c.post("/api/auth/verify", json={"email": "a@example.com", "code": wrong}).status_code
        == 401
    )
    ok = c.post("/api/auth/verify", json={"email": "A@example.com", "code": code})
    assert ok.status_code == 200 and c.get("/api/me").json()["email"] == "a@example.com"
    # spent
    again = TestClient(app).post("/api/auth/verify", json={"email": "a@example.com", "code": code})
    assert again.status_code == 401


def test_code_guessing_is_capped(make_app):
    app, mailer = make_app()
    c = TestClient(app)
    c.post("/api/auth/request", json={"email": "a@example.com"})
    _, code = _last_email(mailer)
    wrong = [f"{n:06d}" for n in range(20) if f"{n:06d}" != code][: A.MAX_CODE_ATTEMPTS]
    for w in wrong:
        c.post("/api/auth/verify", json={"email": "a@example.com", "code": w})
    # even the right code no longer works
    res = c.post("/api/auth/verify", json={"email": "a@example.com", "code": code})
    assert res.status_code == 401


def test_sign_in_requests_are_rate_limited(make_app):
    app, _mailer = make_app()
    c = TestClient(app)
    for _ in range(A.MAX_REQUESTS_PER_HOUR):
        assert c.post("/api/auth/request", json={"email": "a@example.com"}).status_code == 202
    assert c.post("/api/auth/request", json={"email": "a@example.com"}).status_code == 429
    assert c.post("/api/auth/request", json={"email": "not an email"}).status_code == 422
    assert c.post("/api/auth/verify", json={}).status_code == 422


def test_expired_link(make_app, monkeypatch):
    app, mailer = make_app()
    c = TestClient(app)
    c.post("/api/auth/request", json={"email": "a@example.com"})
    token, _ = _last_email(mailer)
    real = A.time.time
    monkeypatch.setattr(A.time, "time", lambda: real() + A.LOGIN_TTL + 1)
    assert c.post("/api/auth/verify", json={"token": token}).status_code == 401


def test_logout(make_app):
    app, mailer = make_app()
    c = sign_in(app, mailer, "a@example.com")
    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/me").status_code == 401


def test_users_only_see_their_own(make_app):
    app, mailer = make_app()
    alice = sign_in(app, mailer, "alice@example.com")
    bob = sign_in(app, mailer, "bob@example.com")

    item = alice.post("/api/items").json()
    photo = alice.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "front"},
        files={"file": ("f.jpg", jpeg(), "image/jpeg")},
    ).json()
    alice.patch(f"/api/items/{item['id']}", json={"release_id": 1})
    alice.patch("/api/settings", json={"currency": "GBP"})
    assert alice.get(photo["url"]).status_code == 200

    # Bob sees nothing of Alice's, and can't touch it
    assert bob.get("/api/items").json() == []
    assert bob.get("/api/items/search", params={"q": "stockholm"}).json()["items"] == []
    assert bob.get("/api/items/search", params={"q": "stockholm"}).json()["fields"]["album"] == 0
    assert alice.get("/api/items/search", params={"q": "stockholm"}).json()["items"]
    for method, url, kw in [
        ("get", f"/api/items/{item['id']}", {}),
        ("patch", f"/api/items/{item['id']}", {"json": {"notes": "mine now"}}),
        ("delete", f"/api/items/{item['id']}", {}),
        ("post", f"/api/items/{item['id']}/identify", {}),
        ("post", f"/api/items/{item['id']}/answer", {"json": {"option": None}}),
        (
            "post",
            f"/api/items/{item['id']}/photos",
            {"data": {"role": "back"}, "files": {"file": ("b.jpg", jpeg(), "image/jpeg")}},
        ),
        ("patch", f"/api/photos/{photo['id']}", {"json": {"role": "back"}}),
        ("put", f"/api/photos/{photo['id']}/crop", {"json": {"x0": 0, "y0": 0, "x1": 1, "y1": 1}}),
        ("delete", f"/api/photos/{photo['id']}/crop", {}),
        ("delete", f"/api/photos/{photo['id']}", {}),
        ("get", photo["url"], {}),
        ("get", photo["thumb"], {}),
    ]:
        assert getattr(bob, method)(url, **kw).status_code == 404, (method, url)
    assert bob.get("/api/settings").json()["currency"] == "USD"
    assert alice.get(f"/api/items/{item['id']}").json()["notes"] is None  # untouched

    # group photos too
    g = alice.post("/api/groups", files={"file": ("g.jpg", jpeg(), "image/jpeg")}).json()
    assert "user_id" not in g
    assert bob.get(f"/api/groups/{g['id']}").status_code == 404
    assert bob.get(g["url"]).status_code == 404 and alice.get(g["url"]).status_code == 200
    boxes = {"boxes": [{"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5}]}
    assert bob.post(f"/api/groups/{g['id']}/items", json=boxes).status_code == 404

    # reports and costs are per user
    assert bob.get("/api/report.pdf").status_code == 200
    assert bob.get("/api/stats/costs").json()["overall"]["records"] == 0


def test_photo_paths_cant_escape(make_app):
    app, _mailer = make_app(auth=False)
    c = TestClient(app)
    for url in ("/photos/x/..%2F..%2Fcollection.sqlite", "/photos/x/a.png", "/photos/_x/a.jpg"):
        assert c.get(url).status_code == 404, url


def test_cross_site_writes_refused(make_app):
    app, mailer = make_app()
    c = sign_in(app, mailer, "a@example.com")
    evil = c.post("/api/items", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    same = c.post("/api/items", headers={"Origin": "https://testserver"})
    assert same.status_code == 201


def test_single_user_mode_is_the_owner(make_app):
    app, _ = make_app(auth=False, owner_email="me@example.com")
    c = TestClient(app)
    me = c.get("/api/me").json()
    assert me["email"] == "me@example.com" and me["auth_required"] is False
    assert c.post("/api/items").status_code == 201


def test_existing_collection_becomes_the_owners(make_app, collection_db):
    """Records from before accounts belong to DEADWAX_OWNER_EMAIL's account."""
    app, _ = make_app(auth=False)
    item = TestClient(app).post("/api/items").json()
    with collection_db.connect() as con:  # as if it predated accounts
        con.execute("UPDATE items SET user_id=NULL")
        con.execute("INSERT INTO settings(key, value) VALUES ('currency', 'SEK')")

    app, mailer = make_app(auth=True, owner_email="me@example.com")
    owner = sign_in(app, mailer, "me@example.com")
    assert [i["id"] for i in owner.get("/api/items").json()] == [item["id"]]
    assert owner.get("/api/settings").json()["currency"] == "SEK"
    stranger = sign_in(app, mailer, "someone@example.com")
    assert stranger.get("/api/items").json() == []


def test_migrate_sqlite_collection(tmp_path, collection_db):
    """The SQLite collection copies into the app's database (Postgres under
    `make test-pg`) and reads back the same; a second run is refused."""
    from deadwax.api.accounts import Accounts
    from deadwax.api.db import Database
    from deadwax.api.migrate import migrate
    from deadwax.api.store import Store

    src = Database.sqlite(tmp_path / "old" / "collection.sqlite")
    store, accounts = Store(src, tmp_path / "photos"), Accounts(src)
    me = accounts.ensure_user("me@example.com")
    item = store.create_item(me["id"], capture_mode="quick")
    store.update_item(item["id"], notes="Björk, first press", value=12.5)
    store.add_photo(item["id"], "front", 10, 20, "p1")
    store.log_call(item["id"], "extract", "claude-haiku-5-5", {"input_tokens": 5}, 0.001)
    store.update_settings(me["id"], currency="EUR")

    copied = migrate(src, collection_db, tmp_path / "photos")
    assert copied["items"] == 1 and copied["photos"] == 1 and copied["api_calls"] == 1

    moved = Store(collection_db, tmp_path / "photos")
    got = moved.get_item(item["id"])
    assert got["notes"] == "Björk, first press" and got["value"] == 12.5
    assert [p["id"] for p in got["photos"]] == ["p1"]
    assert moved.settings(me["id"])["currency"] == "EUR"
    assert moved.search(me["id"], "bjork")[0][0]["id"] == item["id"]
    assert Accounts(collection_db).user_by_email("me@example.com")["id"] == me["id"]
    # new calls get fresh ids after the copied ones
    moved.log_call(item["id"], "compare", "claude-haiku-5-5", {"input_tokens": 1}, 0.0)
    assert len(moved.api_calls(me["id"])) == 2

    with pytest.raises(SystemExit):
        migrate(src, collection_db, tmp_path / "photos")


def test_setting_the_owner_email_later_hands_over_the_collection(make_app):
    """Started once without DEADWAX_OWNER_EMAIL: the placeholder owner got the records.
    Setting the email later moves them (and settings) to the real owner."""
    from deadwax.api.app import PLACEHOLDER_OWNER

    app, _ = make_app(auth=False, owner_email=PLACEHOLDER_OWNER)
    c = TestClient(app)
    item = c.post("/api/items").json()
    c.patch("/api/settings", json={"currency": "SEK"})
    g = c.post("/api/groups", files={"file": ("g.jpg", jpeg(), "image/jpeg")}).json()

    app, mailer = make_app(auth=True, owner_email="me@example.com")
    me = sign_in(app, mailer, "me@example.com")
    assert [i["id"] for i in me.get("/api/items").json()] == [item["id"]]
    assert me.get("/api/settings").json()["currency"] == "SEK"
    assert me.get(f"/api/groups/{g['id']}").status_code == 200
    assert app.state.accounts.user_by_email(PLACEHOLDER_OWNER) is None
