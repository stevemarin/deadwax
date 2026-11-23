"""Phase 1, step 3: AI consent, data export, account deletion, keeping no more than
needed."""

import csv
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from test_accounts import _last_email, sign_in
from test_api import jpeg
from fakes import EXTRACTION, ScriptedClaude, _photo

from deadwax.api.mail import MemoryMailer


@pytest.fixture
def make_app(tmp_path, db):
    from deadwax.api.app import create_app

    path = type(tmp_path)(db.execute("PRAGMA database_list").fetchone()[2])

    def make(*responses, auth=False):
        claude = ScriptedClaude(*responses)
        mailer = MemoryMailer()
        app = create_app(
            data_dir=tmp_path,
            discogs_path=path,
            web_dist=tmp_path / "nope",
            claude_client=claude,
            auth=auth,
            owner_email="me@example.com",
            mailer=mailer,
        )
        return app, claude, mailer

    return make


def _record(client) -> str:
    item = client.post("/api/items").json()
    client.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "label_a"},
        files={"file": ("l.jpg", _photo(), "image/jpeg")},
    )
    return item["id"]


def test_no_photos_go_to_anthropic_without_consent(make_app):
    app, claude, _ = make_app(EXTRACTION)
    c = TestClient(app)
    me = c.get("/api/me").json()
    assert me["ai_consent_at"] is None and me["ai_available"] is True
    item_id = _record(c)

    for res in (
        c.post(f"/api/items/{item_id}/identify?read=true"),
        c.post(f"/api/items/{item_id}/identify?read=true&background=true"),
        c.post("/api/items/read", json={"ids": [item_id]}),
    ):
        assert res.status_code == 403
        assert res.json()["detail"]["code"] == "ai_consent_required"
    assert claude.requests == []
    # matching on barcodes and typed runouts needs no consent: nothing leaves the server
    assert c.post(f"/api/items/{item_id}/identify").status_code == 200
    # nor does finding the records in a group photo (on the photo, locally) or drawing
    # the boxes by hand: without consent the Claude fallback isn't used
    for find in ("true", "false"):
        res = c.post(f"/api/groups?find={find}", files={"file": ("g.jpg", jpeg(), "image/jpeg")})
        assert res.status_code == 201
    assert claude.requests == []

    assert c.put("/api/me/consent", json={"ai": True}).json()["ai_consent_at"]
    assert c.post(f"/api/items/{item_id}/identify?read=true").status_code == 200
    assert len(claude.requests) == 1

    # withdrawing stops new readings
    assert c.put("/api/me/consent", json={"ai": False}).json()["ai_consent_at"] is None
    assert c.post(f"/api/items/{item_id}/identify?read=true").status_code == 403
    # but questions are answered from the Discogs data: no consent needed, nothing sent
    assert c.post(f"/api/items/{item_id}/answer", json={"option": None}).status_code == 200
    assert c.post(f"/api/items/{item_id}/identify").status_code == 200
    assert len(claude.requests) == 1


def test_queued_scan_stops_if_consent_is_withdrawn(make_app, collection_db):
    """A scan queued before consent was withdrawn doesn't run (here: resumed after
    a restart, with consent withdrawn in between)."""
    app, claude, _ = make_app(EXTRACTION)
    c = TestClient(app)
    item_id = _record(c)
    with collection_db.connect() as con:
        con.execute("UPDATE items SET identify_state='queued' WHERE id=?", (item_id,))

    app, claude, _ = make_app(EXTRACTION)  # restart; consent never given
    app.state.jobs[item_id].result(timeout=30)
    item = TestClient(app).get(f"/api/items/{item_id}").json()
    assert item["identify_state"] == "failed"
    assert "agree to photo reading" in item["identify_error"]
    assert claude.requests == []


def test_export(make_app):
    app, _, _ = make_app()
    c = TestClient(app)
    c.patch("/api/settings", json={"currency": "GBP"})
    item = c.post("/api/items").json()
    photo = c.post(
        f"/api/items/{item['id']}/photos",
        data={"role": "front"},
        files={"file": ("f.jpg", jpeg(), "image/jpeg")},
    ).json()
    c.put(f"/api/photos/{photo['id']}/crop", json={"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5})
    c.patch(
        f"/api/items/{item['id']}",
        json={"release_id": 1, "value": 30, "media_grade": "VG+", "notes": "Björk, signed"},
    )

    res = c.get("/api/export.zip")
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(res.content))
    names = set(z.namelist())
    assert {"collection.csv", "collection.json", "README.txt"} <= names
    assert f"photos/{item['id']}/front-{photo['id']}.jpg" in names
    assert f"photos/{item['id']}/front-{photo['id']}-crop.jpg" in names

    rows = list(csv.DictReader(io.StringIO(z.read("collection.csv").decode())))
    assert len(rows) == 1
    row = rows[0]
    assert row["notes"] == "Björk, signed" and row["value"] == "30.0" and row["currency"] == "GBP"
    assert row["discogs_url"].endswith("/release/1") and row["media_grade"] == "VG+"
    data = json.loads(z.read("collection.json"))
    assert data["account"]["email"] == "me@example.com"
    assert data["records"][0]["id"] == item["id"] and "user_id" not in data["records"][0]


def test_delete_account(make_app, tmp_path):
    app, _, mailer = make_app(auth=True)
    alice = sign_in(app, mailer, "alice@example.com")
    bob = sign_in(app, mailer, "bob@example.com")
    alice.put("/api/me/consent", json={"ai": True})
    item_id = _record(alice)
    g = alice.post("/api/groups?find=false", files={"file": ("g.jpg", jpeg(), "image/jpeg")}).json()
    bobs = _record(bob)
    alice.patch("/api/settings", json={"currency": "SEK"})
    from deadwax.api.store import Store

    store = Store(app.state.accounts.db, tmp_path / "photos")
    store.log_call(item_id, "extract", "claude-haiku-5-5", {"input_tokens": 9}, 0.001)

    # needs the email typed back
    bad = alice.request("DELETE", "/api/me", json={"confirm_email": "bob@example.com"})
    assert bad.status_code == 422
    ok = alice.request("DELETE", "/api/me", json={"confirm_email": "Alice@Example.com"})
    assert ok.status_code == 204

    assert alice.get("/api/me").status_code == 401  # session gone
    assert not (tmp_path / "photos" / item_id).exists()
    assert not (tmp_path / "photos" / "_groups" / f"{g['id']}.jpg").exists()
    assert app.state.accounts.user_by_email("alice@example.com") is None
    # the cost log stays, detached from the person
    calls = store.api_calls()
    assert [c["user_id"] for c in calls if c["item_id"] == item_id] == ["deleted"]

    # Bob is untouched
    assert [i["id"] for i in bob.get("/api/items").json()] == [bobs]
    assert (tmp_path / "photos" / bobs).exists()

    # signing up again starts fresh
    again = sign_in(app, mailer, "alice@example.com")
    assert again.get("/api/items").json() == []
    assert again.get("/api/settings").json()["currency"] == "USD"
    assert again.get("/api/me").json()["ai_consent_at"] is None


def test_single_user_owner_cant_delete(make_app):
    app, _, _ = make_app()
    c = TestClient(app)
    res = c.request("DELETE", "/api/me", json={"confirm_email": "me@example.com"})
    assert res.status_code == 409


def test_expired_sign_ins_and_sessions_are_forgotten(make_app, monkeypatch):
    from deadwax.api import accounts as A

    app, _, mailer = make_app(auth=True)
    c = TestClient(app)
    c.post("/api/auth/request", json={"email": "a@example.com"})
    token, _ = _last_email(mailer)
    sign_in(app, mailer, "b@example.com")
    real = A.time.time
    monkeypatch.setattr(A.time, "time", lambda: real() + A.SESSION_TTL + 2 * 86400)
    app.state.accounts.purge_expired()
    with app.state.accounts.db.connect() as con:
        assert con.execute("SELECT count(*) FROM login_requests").scalar() == 0
        assert con.execute("SELECT count(*) FROM sessions").scalar() == 0
