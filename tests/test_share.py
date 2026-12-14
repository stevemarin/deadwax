"""The read-only share page (api/share.py): what's on it, what never is, and its link."""

from __future__ import annotations

import json

from deadwax.api import share
from deadwax.api.accounts import Accounts
from deadwax.api.store import Store


def _store(collection_db, tmp_path):
    store = Store(collection_db, tmp_path / "photos")
    user = Accounts(collection_db).ensure_user("me@example.com")
    return store, user["id"]


def _record(store, user_id, photos=("front",), **fields):
    item = store.create_item(user_id)
    store.update_item(item["id"], **fields)
    for n, role in enumerate(photos):
        pid = f"{item['id']}p{n}"
        store.add_photo(item["id"], role, 10, 10, pid)
        full, thumb = store.photo_paths(item["id"], pid)
        full.write_bytes(b"original")
        thumb.write_bytes(f"thumb {role}".encode())
    return item["id"]


def _page(tmp_path, token="tok"):
    return (tmp_path / "share" / token / "index.html").read_text()


def test_public_fields_only(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    _record(
        store,
        me,
        artist="Nick Drake",
        title="Pink Moon",
        year=1972,
        label="Island Records",
        catno="ILPS 9184",
        release_id=123,
        level="pressing",
        purchase_price=987.65,
        value=4321.0,
        media_grade="VG+",
        notes="SECRET NOTE",
        runouts_json=json.dumps([{"side": "A", "text": "ILPS-9184-A1"}]),
    )
    n = share.build(store, None, me, tmp_path / "share", "tok")
    page = _page(tmp_path)
    assert n == 1
    assert "Pink Moon" in page and "ILPS 9184" in page and "1972" in page
    assert "https://www.discogs.com/release/123" in page
    for private in ("987", "4321", "VG+", "SECRET NOTE", "ILPS-9184-A1"):
        assert private not in page
    # the referrer would carry the link (the token) to Discogs
    assert '<meta name="referrer" content="no-referrer">' in page


def test_text_is_escaped(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    _record(store, me, artist="<script>alert(1)</script>", title='Say "hi" & bye')
    share.build(store, None, me, tmp_path / "share", "tok")
    page = _page(tmp_path)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page and "&amp; bye" in page


def test_only_this_users_live_records(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    other = Accounts(collection_db).ensure_user("other@example.com")["id"]
    _record(store, me, artist="Mine", title="Kept")
    gone = _record(store, me, artist="Mine", title="Deleted one")
    store.delete_item(gone)
    _record(store, other, artist="Theirs", title="Not mine")
    _record(store, me)  # a draft with nothing read yet: nothing to show
    assert share.build(store, None, me, tmp_path / "share", "tok") == 1
    page = _page(tmp_path)
    assert "Kept" in page and "Deleted one" not in page and "Not mine" not in page


def test_one_cover_thumbnail_no_other_photos(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    _record(store, me, photos=("back", "front", "runout_a"), artist="A", title="Has front")
    _record(store, me, photos=("label_a", "inner"), artist="B", title="Label only")
    _record(store, me, photos=("insert",), artist="C", title="No cover")
    share.build(store, None, me, tmp_path / "share", "tok")
    thumbs = sorted(p.read_bytes() for p in (tmp_path / "share" / "tok" / "c").iterdir())
    assert thumbs == [b"thumb front", b"thumb label_a"]  # never an original, back, dead wax


def test_album_shows_master_link_and_badge(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    _record(
        store,
        me,
        artist="The Beatles",
        title="Revolver",
        year=1966,
        level="album",
        master_id=42,
        album_release_id=7,
    )
    share.build(store, None, me, tmp_path / "share", "tok")
    page = _page(tmp_path)
    assert "https://www.discogs.com/master/42" in page
    assert '<span class="badge">Album</span>' in page


def test_sorted_like_the_collection(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    _record(store, me, artist="Zappa", title="Z")
    _record(store, me, artist="The Band", title="B")
    _record(store, me, artist="Abba", title="A")
    recs = share.records(store, None, me)
    assert [r["artist"] for r in recs] == ["Abba", "The Band", "Zappa"]


def test_link_and_folder(collection_db, tmp_path):
    store, me = _store(collection_db, tmp_path)
    _record(store, me, artist="A", title="B")
    token_file, out = tmp_path / "share.token", tmp_path / "share"
    first = share.token_for(token_file)
    assert share.token_for(token_file) == first  # stable across rebuilds
    assert len(first) >= 20 and token_file.stat().st_mode & 0o077 == 0
    share.build(store, None, me, out, first)
    assert (out / "index.html").read_text().count("<li") == 0  # the root lists nothing
    # a new link: the old page goes
    second = share.token_for(token_file, new=True)
    assert second != first
    share.build(store, None, me, out, second)
    assert {p.name for p in out.iterdir()} == {"index.html", second}
    share.clear(out)
    assert [p.name for p in out.iterdir()] == ["index.html"]
