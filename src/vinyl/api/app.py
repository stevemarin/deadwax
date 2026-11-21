"""HTTP API for the web app.

    uvicorn vinyl.api.app:app --reload

Env:
    VINYL_DATA      data directory (default ./data)
    VINYL_DISCOGS   Discogs DB path (default $VINYL_DATA/db/current.sqlite)
    VINYL_WEB_DIST  built front-end to serve at / (default ./web/dist, if present)
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vinyl.discogs import normalize as N
from vinyl.identify import compare as cmp
from vinyl.identify.certainty import match_certainty
from vinyl.identify.service import identify, run_compare

from .discogs_db import DiscogsDB, NotBuilt
from .images import BadImage, save_upload
from .store import ROLES, SEARCH_FIELDS, Store

MAX_UPLOAD = 40 * 1024 * 1024
# Roles that hold one photo: uploading again replaces it. Others accumulate.
SINGLE_ROLES = {r for r in ROLES if r not in ("runout", "other", "gatefold")}


class Answer(BaseModel):
    option: int | None = None  # index into the open question's options; None = can't tell


class ItemPatch(BaseModel):
    status: str | None = None
    release_id: int | None = None
    notes: str | None = None
    rating: int | None = Field(None, ge=1, le=5)  # null clears
    # Your own call on the match; set automatically when release_id changes.
    match_confidence: Literal["high", "medium", "low"] | None = None


def release_details(rel: dict) -> dict:
    """Fields copied from a Discogs release onto an item, so the collection lists,
    sorts and searches without the Discogs DB."""
    first_label = rel["labels"][0] if rel["labels"] else {}
    return dict(
        master_id=rel["master_id"],
        artist=rel["artists_display"],
        title=rel["title"],
        year=rel["year"],
        released=N.release_date(rel["released"], rel["year"]),
        label=first_label.get("name"),
        catno=first_label.get("catno"),
        tracks="\n".join(t["title"] for t in rel["tracks"] if t["title"]),
    )


def create_app(
    data_dir: Path | None = None,
    discogs_path: Path | None = None,
    web_dist: Path | None = None,
    claude_client=None,
) -> FastAPI:
    """claude_client: inject a stand-in for anthropic.Anthropic() (tests)."""
    data_dir = data_dir or Path(os.environ.get("VINYL_DATA", "data"))
    discogs_path = discogs_path or Path(
        os.environ.get("VINYL_DISCOGS", data_dir / "db" / "current.sqlite")
    )
    web_dist = web_dist or Path(os.environ.get("VINYL_WEB_DIST", "web/dist"))

    store = Store(data_dir / "collection.sqlite", data_dir / "photos")
    discogs = DiscogsDB(discogs_path)
    app = FastAPI(title="vinyl")
    _fill_release_details(store, discogs)
    _fill_match_certainty(store)

    def photo_path(item_id: str, photo_id: str) -> Path:
        return store.photo_paths(item_id, photo_id)[0]

    def item_or_404(item_id: str) -> dict:
        item = store.get_item(item_id)
        if item is None:
            raise HTTPException(404, "item not found")
        return item

    # -- status -------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "discogs_db": discogs.available()}

    # -- collection ---------------------------------------------------------
    @app.get("/api/items")
    def list_items(status: str | None = None):
        return store.list_items(status)

    @app.get("/api/items/search")  # before /api/items/{item_id}, which would swallow it
    def search_items(q: str, field: str | None = None):
        """Full-text search of your collection. `fields` counts matches per field
        (artist, album, song, ...) so the UI can offer to narrow to one."""
        if field is not None and field not in SEARCH_FIELDS:
            raise HTTPException(422, f"field must be one of {', '.join(SEARCH_FIELDS)}")
        items, counts = store.search(q, field)
        return {"items": items, "fields": counts}

    @app.post("/api/items", status_code=201)
    def create_item():
        return store.create_item()

    @app.get("/api/items/{item_id}")
    def get_item(item_id: str):
        return item_or_404(item_id)

    @app.patch("/api/items/{item_id}")
    def patch_item(item_id: str, patch: ItemPatch):
        item = item_or_404(item_id)
        fields = patch.model_dump(exclude_unset=True)
        if fields.get("status") not in (None, "draft", "confirmed", "unmatched"):
            raise HTTPException(422, "bad status")
        if fields.get("release_id") is not None:
            # copy display fields from Discogs so the collection lists without it
            try:
                rel = discogs.release(fields["release_id"])
            except NotBuilt as e:
                raise HTTPException(503, str(e))
            if rel is None:
                raise HTTPException(404, "release not found")
            fields.update(release_details(rel))
            fields.setdefault("status", "confirmed")
            level, basis = match_certainty(item.get("identify"), fields["release_id"])
            fields["match_basis"] = basis
            fields.setdefault("match_confidence", level)
        return store.update_item(item_id, **fields)

    @app.delete("/api/items/{item_id}", status_code=204)
    def delete_item(item_id: str):
        if not store.delete_item(item_id):
            raise HTTPException(404, "item not found")

    # -- photos -------------------------------------------------------------
    @app.post("/api/items/{item_id}/photos", status_code=201)
    async def upload_photo(item_id: str, role: str = Form(...), file: UploadFile = File(...)):
        item = item_or_404(item_id)
        if role not in ROLES:
            raise HTTPException(422, f"role must be one of {', '.join(ROLES)}")
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "photo too large")
        photo_id = uuid.uuid4().hex[:12]
        full, thumb = store.photo_paths(item_id, photo_id)
        try:
            # decoding/resizing a 48 MP photo takes a moment; keep the loop free
            w, h = await asyncio.to_thread(save_upload, data, full, thumb)
        except BadImage as e:
            raise HTTPException(422, str(e))
        if role in SINGLE_ROLES:
            for p in item["photos"]:
                if p["role"] == role:
                    store.delete_photo(p["id"])
        return store.add_photo(item_id, role, w, h, photo_id)

    @app.delete("/api/photos/{photo_id}", status_code=204)
    def delete_photo(photo_id: str):
        if not store.delete_photo(photo_id):
            raise HTTPException(404, "photo not found")

    @app.post("/api/items/{item_id}/identify")
    async def identify_item(item_id: str, claude: bool = True):
        item = item_or_404(item_id)
        if not item["photos"]:
            raise HTTPException(422, "take some photos first")
        result = await asyncio.to_thread(
            identify, item, photo_path, discogs, use_claude=claude, claude_client=claude_client
        )
        store.save_identify(item_id, result)
        return store.get_item(item_id)

    @app.post("/api/items/{item_id}/answer")
    async def answer_question(item_id: str, answer: Answer):
        """Answer the comparison's open question. Narrows candidates locally; only
        calls Claude again if more than one candidate is left."""
        item = item_or_404(item_id)
        result = item.get("identify") or {}
        state = result.get("compare")
        if not state or not state.get("question"):
            raise HTTPException(409, "no open question")
        if answer.option is not None and not 0 <= answer.option < len(state["question"]["options"]):
            raise HTTPException(422, "bad option")
        state = cmp.apply_answer(state, answer.option)
        if state["needs_rerun"]:
            state = await asyncio.to_thread(
                run_compare,
                item,
                photo_path,
                discogs,
                result.get("extraction"),
                state,
                claude_client=claude_client,
                warnings=result.setdefault("warnings", []),
            )
        result["compare"] = state
        store.save_identify(item_id, result)
        return store.get_item(item_id)

    app.mount("/photos", StaticFiles(directory=store.photo_dir), name="photos")

    # -- Discogs ------------------------------------------------------------
    @app.get("/api/search")
    def search(q: str, vinyl_only: bool = True):
        try:
            return discogs.search(q, vinyl_only=vinyl_only)
        except NotBuilt as e:
            raise HTTPException(503, str(e))

    @app.get("/api/releases/{release_id}")
    def release(release_id: int):
        try:
            rel = discogs.release(release_id)
        except NotBuilt as e:
            raise HTTPException(503, str(e))
        if rel is None:
            raise HTTPException(404, "release not found")
        return rel

    # -- front-end (production build) --------------------------------------
    if web_dist.is_dir():
        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = (web_dist / path).resolve()
            if path and f.is_file() and web_dist.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(web_dist / "index.html")  # client-side routes

    return app


def _fill_release_details(store: Store, discogs: DiscogsDB) -> None:
    """Items matched before release dates/tracks were stored get them now (once:
    a release missing from the DB is marked with empty tracks so it isn't retried).
    Skipped quietly while the Discogs DB isn't built."""
    todo = store.missing_release_details()
    if not todo or not discogs.available():
        return
    for item_id, release_id in todo:
        try:
            rel = discogs.release(release_id)
        except (NotBuilt, sqlite3.Error):
            return  # DB missing or mid-rebuild; try again next start
        fields = release_details(rel) if rel else {"tracks": ""}
        store.update_item(item_id, touch=False, **fields)


def _fill_match_certainty(store: Store) -> None:
    """Items matched before match certainty was recorded get it from their saved
    identification result (no Discogs DB or API needed)."""
    for item_id in store.missing_match_certainty():
        item = store.get_item(item_id)
        if item is None or item["release_id"] is None:
            continue
        level, basis = match_certainty(item["identify"], item["release_id"])
        store.update_item(item_id, touch=False, match_confidence=level, match_basis=basis)


app = create_app()
