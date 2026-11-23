"""HTTP API for the web app.

    uvicorn deadwax.api.app:app --reload

Env:
    DEADWAX_DATA      data directory (default ./data)
    DEADWAX_DATABASE_URL  the collection database: postgresql://... (default: the SQLite
                    file $DEADWAX_DATA/collection.sqlite, fine for one user on one machine)
    DEADWAX_DISCOGS   Discogs DB path (default $DEADWAX_DATA/db/current.sqlite)
    DEADWAX_WEB_DIST  built front-end to serve at / (default ./web/dist, if present)
    DEADWAX_AUTH      off (default): single-user, no sign-in, everything is the owner's;
                    on: email sign-in, each user sees only their own collection
    DEADWAX_OWNER_EMAIL  the owner's account: records from before accounts belong to it,
                    and in single-user mode every request acts as it (default owner@deadwax.invalid, a placeholder;
                    its records move to the real owner once this is set)
    DEADWAX_PUBLIC_URL   base URL for links in emails (default: the request's own)
    DEADWAX_MAIL      how email is sent (see mail.py; default: written to the log)
    DISCOGS_CONSUMER_KEY / DISCOGS_CONSUMER_SECRET  the registered Discogs app (import)
    DEADWAX_SECRET_KEY   encrypts stored Discogs tokens (default: data/secret.key, made once)
"""

from __future__ import annotations

import asyncio
import datetime as dt
import functools
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from deadwax.discogs import normalize as N
from deadwax.identify import (
    costs,
    deadwax,
    detect,
    extract,
    levels,
    pressings,
    runout_check,
    segment,
)
from deadwax.identify import runouts as runout_match
from deadwax.identify.certainty import match_certainty
from deadwax.identify.match import Evidence
from deadwax.identify.service import identify, read_items, readable, readings_of

from . import discogs_account as dga
from . import export, mail, record_level, report
from .accounts import SESSION_TTL, Accounts, TooManyRequests, normalize_email
from .db import Database
from .discogs_db import DiscogsDB, NotBuilt
from .images import BadImage, clear_crop, cut_out, normalize_box, save_crop, save_upload
from .record_level import release_details
from .store import CROP_KINDS, MULTI_ROLES, ROLES, SEARCH_FIELDS, Store

MAX_UPLOAD = 40 * 1024 * 1024
# Background jobs at once: reading a batch's covers (one Claude call per ~10 records)
# and identifications (local). Keep it low so big batches don't trip API rate limits.
IDENTIFY_WORKERS = 2
# A batch the phone never finished (closed mid-way) is read this long after it was made.
READ_LATER_S = 15 * 60
# Roles that hold one photo: uploading again replaces it. Others accumulate.
SINGLE_ROLES = {r for r in ROLES if r not in MULTI_ROLES}
log = logging.getLogger("uvicorn.error")  # lands in the server log
# A suggested crop covering nearly the whole photo isn't worth a crop file.
MAX_AUTO_CROP_AREA = 0.9
MAX_GROUP_RECORDS = 40
SESSION_COOKIE = "deadwax_session"
# The cookie name from when the app was called Crate: still accepted, so a phone signed
# in before the rename stays signed in until the session expires.
OLD_SESSION_COOKIE = "crate_session"
# The owner account before DEADWAX_OWNER_EMAIL is set. ".invalid" can never receive mail,
# so nobody can sign in as it.
PLACEHOLDER_OWNER = "owner@deadwax.invalid"
PHOTO_NAME = re.compile(r"^[A-Za-z0-9]+(_thumb|_crop|_strip|_stripc)?\.jpg$")


class Answer(BaseModel):
    option: int | None = None  # index into the open question's options; None = can't tell
    undo: bool = False  # take back the last answer instead


CaptureMode = Literal["quick", "full"]
Grade = Literal["M", "NM", "VG+", "VG", "G+", "G", "F", "P"]


class NewItem(BaseModel):
    capture_mode: CaptureMode | None = None


class RunoutIn(BaseModel):
    side: Literal["A", "B", "C", "D", "E", "F"]
    text: str = Field(max_length=200)  # as etched/stamped, symbols included


class ItemPatch(BaseModel):
    status: str | None = None
    release_id: int | None = None
    notes: str | None = None
    rating: int | None = Field(None, ge=1, le=5)  # null clears
    # Your own call on the match; set automatically when release_id changes.
    match_confidence: Literal["high", "medium", "low"] | None = None
    capture_mode: CaptureMode | None = None
    # Your own numbers, in the collection's currency (never fetched from anywhere).
    purchase_price: float | None = Field(None, ge=0, le=10_000_000)
    purchase_date: dt.date | None = None
    value: float | None = Field(None, ge=0, le=10_000_000)
    media_grade: Grade | None = None
    sleeve_grade: Grade | None = None
    # Runouts you typed, one per side. Replaces what was there; [] / null clears.
    runouts: list[RunoutIn] | None = Field(None, max_length=12)
    # true: your pressing isn't in Discogs, keep the record at its album / edition
    # (identification won't change it); false: let identification decide again.
    keep_level: bool | None = None


class PhotoPatch(BaseModel):
    role: str


class Box(BaseModel):
    x0: float = Field(ge=0, le=1)
    y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1)
    y1: float = Field(ge=0, le=1)
    kind: Literal["cover", "label", "other"] = "other"


class GroupItems(BaseModel):
    boxes: list[Box] = Field(min_length=1, max_length=MAX_GROUP_RECORDS)
    # The backs, photographed in the same positions: a second group photo and a box per
    # record (same order as `boxes`; null = no back for that one).
    back_group: str | None = None
    back_boxes: list[Box | None] | None = Field(None, max_length=MAX_GROUP_RECORDS)
    # The records out of their sleeves, laid out like the covers: a photo of their side A
    # labels and one of side B (flipped in place), a box per record in the same order
    # (null = no label for that one; paired by position on the phone).
    label_group: str | None = None
    label_boxes: list[Box | None] | None = Field(None, max_length=MAX_GROUP_RECORDS)
    label_b_group: str | None = None
    label_b_boxes: list[Box | None] | None = Field(None, max_length=MAX_GROUP_RECORDS)
    # Read the new records' cut-outs with Claude, all in one request (in the background).
    read: bool = False
    # Or wait: the phone adds each record's other photos (labels it missed, extras) and
    # then asks for one read of the whole batch (POST /api/items/read). Records wait in
    # identify_state 'waiting'; ones still waiting after READ_LATER_S are read anyway.
    read_later: bool = False


class ReadBatch(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=MAX_GROUP_RECORDS)


class LoginRequestIn(BaseModel):
    email: str = Field(max_length=254)


class ConsentIn(BaseModel):
    ai: bool  # photos may be sent to Anthropic for reading and comparing


class DeleteAccountIn(BaseModel):
    confirm_email: str = Field(max_length=254)  # typed by the user: no accidental deletes


class LoginVerifyIn(BaseModel):
    token: str | None = Field(None, max_length=200)  # from the emailed link
    email: str | None = Field(None, max_length=254)  # or email + the 6-digit code
    code: str | None = Field(None, max_length=12)


def current_user(request: Request) -> dict:
    """The signed-in user (or, in single-user mode, the owner). 401 otherwise.
    Module-level (not inside create_app) so FastAPI can resolve it as a dependency."""
    state = request.app.state
    if not state.auth_required:
        # re-read: consent and other account fields change
        return state.accounts.user(state.owner["id"]) or state.owner
    sid = request.cookies.get(SESSION_COOKIE) or request.cookies.get(OLD_SESSION_COOKIE)
    user = state.accounts.session_user(sid) if sid else None
    if user is None:
        raise HTTPException(401, "sign in first")
    return user


CurrentUser = Annotated[dict, Depends(current_user)]


class SettingsPatch(BaseModel):
    currency: str | None = Field(None, pattern=r"^[A-Z]{3}$")  # ISO 4217
    # preferred pressing countries, in order, comma-separated Discogs names ("" = none)
    countries: str | None = Field(None, max_length=300, pattern=r"^[\w .&'()-]*(,[\w .&'()-]+)*$")


def create_app(
    data_dir: Path | None = None,
    discogs_path: Path | None = None,
    web_dist: Path | None = None,
    claude_client=None,
    auth: bool | None = None,
    owner_email: str | None = None,
    mailer: mail.Mailer | None = None,
    database_url: str | None = None,
    discogs_transport=None,
) -> FastAPI:
    """claude_client: inject a stand-in for anthropic.Anthropic() (tests).
    auth / owner_email / mailer default to DEADWAX_AUTH / DEADWAX_OWNER_EMAIL / DEADWAX_MAIL."""
    data_dir = data_dir or Path(os.environ.get("DEADWAX_DATA", "data"))
    discogs_path = discogs_path or Path(
        os.environ.get("DEADWAX_DISCOGS", data_dir / "db" / "current.sqlite")
    )
    web_dist = web_dist or Path(os.environ.get("DEADWAX_WEB_DIST", "web/dist"))

    database_url = database_url or os.environ.get("DEADWAX_DATABASE_URL")
    db = Database(database_url) if database_url else Database.sqlite(data_dir / "collection.sqlite")
    store = Store(db, data_dir / "photos")
    accounts = Accounts(db)
    links = dga.DiscogsLinks(db, dga.load_key(data_dir))
    discogs = DiscogsDB(discogs_path)
    app = FastAPI(title="deadwax")
    app.state.store = store  # tests set up states the API only reaches by many steps
    _fill_release_details(store, discogs)
    _fill_match_certainty(store)
    _fill_levels(store, discogs)

    # Accounts. The owner's account holds everything from before accounts existed;
    # with auth off, every request acts as the owner (the app works as it always did).
    if auth is None:
        auth = os.environ.get("DEADWAX_AUTH", "off").lower() in ("on", "1", "true")
    owner_email = normalize_email(
        owner_email or os.environ.get("DEADWAX_OWNER_EMAIL", PLACEHOLDER_OWNER)
    )
    if owner_email is None:
        raise RuntimeError("DEADWAX_OWNER_EMAIL isn't an email address")
    owner = accounts.ensure_user(owner_email)
    store.adopt_orphans(owner["id"])
    # Started once before DEADWAX_OWNER_EMAIL was set? Then the placeholder owner holds
    # the collection. It can't sign in (.invalid gets no email): hand it over.
    placeholder = accounts.user_by_email(PLACEHOLDER_OWNER)
    if placeholder and placeholder["id"] != owner["id"]:
        store.reassign_user(placeholder["id"], owner["id"])
        accounts.delete_user(placeholder["id"])
    app.state.accounts = accounts
    app.state.auth_required = auth
    app.state.owner = owner
    app.state.links = links
    app.state.mailer = mailer or mail.from_env()
    public_url = os.environ.get("DEADWAX_PUBLIC_URL")

    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        """With cookie sign-in, refuse writes from other sites (CSRF). Browsers send
        Origin on cross-site POSTs; SameSite=Lax already covers most, this the rest."""
        if auth and request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            host = request.headers.get("x-forwarded-host") or request.headers.get("host")
            if origin and urlsplit(origin).netloc != host:
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)

    def claude_on() -> bool:
        """Photo reading with Claude is set up (an API key, or a test stand-in).
        Defined before the job queue: resumed jobs use it straight away."""
        return claude_client is not None or extract.available()

    def photo_path(item_id: str, photo_id: str) -> Path:
        return store.photo_paths(item_id, photo_id)[0]

    def log_calls(item_id: str, calls: list[dict], user_id: str | None = None) -> None:
        for c in calls:
            store.log_call(
                item_id,
                c["stage"],
                c["model"],
                c["usage"],
                costs.cost_usd(c["model"], c["usage"]),
                user_id=user_id,
            )

    def log_shared(item_ids: list[str], calls: list[dict], user_id: str | None) -> None:
        """A request that read several records: each gets its share of the tokens, so
        per-record costs stay meaningful."""
        n = max(1, len(item_ids))
        for c in calls:
            share = {k: v / n for k, v in c["usage"].items()}
            for item_id in item_ids:
                log_calls(item_id, [{**c, "usage": share}], user_id=user_id)

    def finish_identify(item: dict, reading: dict | None, warning: str | None) -> None:
        result = identify(
            item,
            photo_path,
            discogs,
            reading=reading,
            preferred_countries=store.preferred_countries(item.get("user_id")),
        )
        if warning:
            result["warnings"].append(warning)
            result["read_error"] = warning
        elif reading is None and not result.get("extraction"):
            # A later local match (no reading) mustn't hide that reading failed: the
            # failure stays on the record until a read succeeds.
            prev = (item.get("identify") or {}).get("read_error")
            if prev:
                result["warnings"].append(prev)
                result["read_error"] = prev
        prev_check = (item.get("identify") or {}).get("runout_check")
        if prev_check:
            result["runout_check"] = prev_check  # what the dead wax showed still holds
        store.save_identify(item["id"], result)
        apply_level(item["id"], result)
        if reading is not None:
            apply_suggested_crops(item, reading)

    def apply_level(item_id: str, result: dict) -> None:
        """The record takes the level its identification supports (album, edition or
        pressing; record_level.py), unless you picked its release, it was imported, or
        you marked it unmatched."""
        current = store.get_item(item_id)
        if current is None or not record_level.recomputable(current):
            return
        try:
            fields = record_level.from_identification(result.get("level"), discogs)
        except (NotBuilt, sqlite3.Error):
            return  # DB missing or mid-rebuild: the backfill tries again on start
        store.update_item(item_id, touch=False, **fields)

    def run_identify(item: dict, read: bool = False) -> None:
        """Match the record; with read=True, read its photos with Claude first."""
        reading, warning = None, None
        if read:
            readings, calls, warning = read_items([item], photo_path, claude_client=claude_client)
            log_calls(item["id"], calls, user_id=item.get("user_id"))
            reading = readings[0]
        finish_identify(item, reading, warning)

    def crop_photo(photo: dict, box: dict | None, kind: str, source: str) -> dict | None:
        full, thumb = store.photo_paths(photo["item_id"], photo["id"])
        crop_file = store.crop_path(photo["item_id"], photo["id"])
        if box is None:
            clear_crop(full, crop_file, thumb)
            # a user's "no crop" is remembered so suggestions don't re-crop it
            return store.set_crop(photo["id"], {"source": "user"} if source == "user" else None)
        save_crop(full, box, crop_file, thumb)
        return store.set_crop(photo["id"], {**box, "kind": kind, "source": source})

    def apply_suggested_crops(item: dict, extraction: dict | None) -> None:
        """Crops the extraction suggested (covers, labels). Never overrides a crop
        you made yourself; photos are numbered in the order extraction saw them."""
        for c in (extraction or {}).get("crops") or []:
            n = c.get("photo")
            seen = readable(item["photos"])  # numbered as the reading saw them
            if not isinstance(n, int) or not 1 <= n <= len(seen):
                continue
            photo = seen[n - 1]
            current = store.get_photo(photo["id"])
            if current is None or current["role"].startswith("runout"):
                continue
            if current["crop_locked"]:
                continue
            box = normalize_box(c, min_side=0.1)
            if (
                box is None
                or (box["x1"] - box["x0"]) * (box["y1"] - box["y0"]) > MAX_AUTO_CROP_AREA
            ):
                continue
            kind = c.get("kind") if c.get("kind") in CROP_KINDS else "other"
            try:
                crop_photo(current, box, kind, "auto")
            except OSError:
                continue  # photo file missing; nothing to crop

    # Background identification (batch scanning): the phone uploads and moves on;
    # the result is on the item when it's done. Threads, not asyncio tasks, so jobs
    # don't depend on the server's event loop or a request staying open.
    jobs = ThreadPoolExecutor(max_workers=IDENTIFY_WORKERS, thread_name_prefix="identify")
    app.state.jobs = {}  # item id -> Future (tests wait on these)

    def consent_lost(item: dict) -> bool:
        owner_of_item = accounts.user(item.get("user_id") or "")
        return claude_on() and not (owner_of_item or {}).get("ai_consent_at")

    def background_job(item_id: str, read: bool = False) -> None:
        item = store.get_item(item_id)
        if item is None:
            return
        if read and consent_lost(item):
            # consent withdrawn (or never given) while this waited in the queue
            store.update_item(
                item_id,
                touch=False,
                identify_state="failed",
                identify_error="agree to photo reading in Settings, then identify again",
            )
            return
        store.update_item(item_id, touch=False, identify_state="running", identify_error=None)
        try:
            run_identify(item, read)
            store.update_item(item_id, touch=False, identify_state="done")
        except Exception as e:  # keep the worker alive; the item shows the failure
            store.update_item(item_id, touch=False, identify_state="failed", identify_error=str(e))

    def queue_identify(item_id: str, read: bool = False) -> Future:
        store.update_item(item_id, touch=False, identify_state="queued", identify_error=None)
        fut = jobs.submit(background_job, item_id, read)
        app.state.jobs[item_id] = fut
        return fut

    def read_batch_job(item_ids: list[str]) -> None:
        """Read a batch's covers in one request, then match each record."""
        items = [i for i in (store.get_item(x) for x in item_ids) if i is not None]
        if not items:
            return
        if consent_lost(items[0]):
            for it in items:
                store.update_item(
                    it["id"],
                    touch=False,
                    identify_state="failed",
                    identify_error="agree to photo reading in Settings, then identify again",
                )
            return
        for it in items:
            store.update_item(it["id"], touch=False, identify_state="running", identify_error=None)
        try:
            readings, calls, warning = read_items(items, photo_path, claude_client=claude_client)
            log_shared([it["id"] for it in items], calls, items[0].get("user_id"))
        except Exception as e:
            readings, warning = [None] * len(items), f"reading the covers failed: {e}"
        for it, reading in zip(items, readings):
            try:
                finish_identify(it, reading, warning)
                store.update_item(it["id"], touch=False, identify_state="done")
            except Exception as e:
                store.update_item(
                    it["id"], touch=False, identify_state="failed", identify_error=str(e)
                )

    def queue_read_batch(item_ids: list[str]) -> Future:
        for i in item_ids:
            store.update_item(i, touch=False, identify_state="queued", identify_error=None)
        fut = jobs.submit(read_batch_job, item_ids)
        for i in item_ids:
            app.state.jobs[i] = fut
        return fut

    def item_or_404(item_id: str, user: dict) -> dict:
        """Someone else's record is "not found", same as one that doesn't exist."""
        item = store.get_item(item_id)
        if item is None or item.get("user_id") != user["id"]:
            raise HTTPException(404, "item not found")
        return item

    def photo_or_404(photo_id: str, user: dict) -> dict:
        photo = store.get_photo(photo_id)
        if photo is None or store.owner_of(photo["item_id"]) != user["id"]:
            raise HTTPException(404, "photo not found")
        return photo

    def require_ai_consent(user: dict) -> None:
        """Nothing goes to Anthropic without the user's say-so (App Store 5.1.2(i);
        good practice anyway). Barcodes and manual search work without it."""
        if claude_on() and not user.get("ai_consent_at"):
            raise HTTPException(
                403,
                {
                    "code": "ai_consent_required",
                    "message": "Reading photos uses Anthropic's Claude; agree to that first.",
                },
            )

    # -- Discogs import ------------------------------------------------------------
    def discogs_api(token: str | None = None, secret: str | None = None) -> dga.DiscogsAPI:
        if not dga.configured():
            raise HTTPException(503, "Discogs import isn't set up on this server")
        return dga.DiscogsAPI(
            os.environ["DISCOGS_CONSUMER_KEY"],
            os.environ["DISCOGS_CONSUMER_SECRET"],
            token,
            secret,
            transport=discogs_transport,
            sleep=(lambda _s: None) if discogs_transport else time.sleep,
        )

    imports = ThreadPoolExecutor(max_workers=1, thread_name_prefix="discogs")
    app.state.imports = {}  # user id -> Future (tests wait on these)

    def run_import(user_id: str) -> None:
        """Read the user's Discogs collection and wantlist into Deadwax. Collection
        entries already imported (by instance id, deleted ones too) are skipped."""
        creds = links.credentials(user_id)
        if creds is None:
            return
        username, token, secret = creds
        api = discogs_api(token, secret)
        coll = {"done": 0, "total": 0, "added": 0, "skipped": 0}
        wants_p = {"done": 0, "total": 0}
        progress = {"collection": coll, "wants": wants_p}
        links.set_import(user_id, "running", progress)
        try:
            seen = store.imported_instance_ids(user_id)
            for entry, total in api.collection(username):
                coll["total"] = total
                coll["done"] += 1
                instance = entry.get("instance_id")
                if instance in seen:
                    coll["skipped"] += 1
                else:
                    import_entry(user_id, entry)
                    if instance is not None:
                        seen.add(instance)
                    coll["added"] += 1
                if coll["done"] % 25 == 0:
                    links.set_import(user_id, "running", progress)
            wants, added = [], {}
            for entry, total in api.wantlist(username):
                wants_p["total"], wants_p["done"] = total, wants_p["done"] + 1
                w = dga.summary(entry)
                fields = local_details(w.release_id)
                if fields:
                    w.master_id = fields.get("master_id") or w.master_id
                wants.append(w)
                added[w.release_id] = dga.parse_date(entry.get("date_added")) or 0.0
            links.replace_wants(user_id, wants, added)
            links.set_import(user_id, "done", progress)
        except Exception as e:  # network, Discogs errors: the link shows what happened
            links.set_import(user_id, "failed", progress, error=str(e))

    def local_details(release_id: int) -> dict | None:
        try:
            rel = discogs.release(release_id)
        except (NotBuilt, sqlite3.Error):
            return None
        if rel is None:
            return None
        return {**release_details(rel), **record_level.chosen(rel, record_level.DISCOGS)}

    def import_entry(user_id: str, entry: dict) -> None:
        s = dga.summary(entry)
        fields = local_details(s.release_id) or {
            # newer than the dump: what Discogs sent with the entry
            "master_id": s.master_id,
            "artist": s.artist,
            "title": s.title,
            "year": s.year,
            "label": s.label,
            "catno": s.catno,
            "level": "pressing",
            "level_by": record_level.DISCOGS,
            "level_note": "",
        }
        rating = entry.get("rating") or None
        store.create_imported(
            user_id,
            dga.parse_date(entry.get("date_added")),
            status="confirmed",
            release_id=s.release_id,
            source="discogs",
            discogs_instance_id=entry.get("instance_id"),
            discogs_release_id=s.release_id,
            rating=rating if rating and 1 <= rating <= 5 else None,
            match_basis="Imported from your Discogs collection; not checked against photos yet.",
            **fields,
        )

    def start_import(user_id: str) -> None:
        current = app.state.imports.get(user_id)
        if current is not None and not current.done():
            return
        app.state.imports[user_id] = imports.submit(run_import, user_id)

    def with_extras(item: dict, user: dict) -> dict:
        """The item as the API returns it: plus how it relates to the wantlist (its
        release, or the identification's best guess)."""
        rid, mid = item.get("release_id"), item.get("master_id")
        if rid is None:
            r = item.get("identify") or {}
            best = (r.get("narrow") or {}).get("choice") or (r.get("assessment") or {}).get(
                "release_id"
            )
            cand = next((c for c in r.get("candidates") or [] if c["id"] == best), None)
            rid, mid = best, (cand or {}).get("master_id")
        return {**item, "wantlist": links.wanted(user["id"], rid, mid) if rid or mid else None}

    # -- status -------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "discogs_db": discogs.available()}

    # -- accounts -------------------------------------------------------------
    def me_out(user: dict) -> dict:
        return {
            "id": user["id"],
            "email": user["email"],
            "auth_required": auth,
            "ai_consent_at": user.get("ai_consent_at"),
            # whether photo reading is set up at all (no API key: barcode-only)
            "ai_available": claude_on(),
        }

    @app.get("/api/me")
    def me(user: CurrentUser):
        return me_out(user)

    @app.put("/api/me/consent")
    def set_consent(body: ConsentIn, user: CurrentUser):
        """Agree to, or withdraw, sending photos to Anthropic. Withdrawing stops new
        scans; what was already identified stays."""
        return me_out(accounts.set_ai_consent(user["id"], body.ai) or user)

    @app.delete("/api/me", status_code=204)
    def delete_account(
        body: DeleteAccountIn, request: Request, response: Response, user: CurrentUser
    ):
        """Delete the account and everything in it. Permanent."""
        if normalize_email(body.confirm_email) != user["email"]:
            raise HTTPException(422, "type your account's email address to confirm")
        if not auth and user["id"] == owner["id"]:
            raise HTTPException(409, "single-user mode: there's no account to delete")
        store.delete_user_data(user["id"], unowned_groups=user["id"] == owner["id"])
        links.delete_user(user["id"])
        accounts.delete_user(user["id"])
        response.delete_cookie(SESSION_COOKIE)
        response.delete_cookie(OLD_SESSION_COOKIE)

    @app.get("/api/export.zip")
    def export_data(user: CurrentUser):
        """Everything you've put in: CSV + JSON + every photo."""
        items = [store.get_item(i["id"]) for i in store.list_items(user["id"])]
        out = export.build_zip(
            [i for i in items if i is not None],
            user,
            store.settings(user["id"]),
            photo_path,
            store.crop_path,
            wants=links.wants(user["id"]),
        )

        def chunks():
            try:
                while block := out.read(1 << 20):
                    yield block
            finally:
                out.close()  # deletes the temp file

        name = f"deadwax-export-{dt.date.today().isoformat()}.zip"
        return StreamingResponse(
            chunks(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.post("/api/auth/request", status_code=202)
    def request_login(body: LoginRequestIn, request: Request):
        """Email a sign-in link and code. Says the same whether or not the address has
        an account (signing in creates one)."""
        email = normalize_email(body.email)
        if email is None:
            raise HTTPException(422, "that doesn't look like an email address")
        try:
            req = accounts.request_login(email)
        except TooManyRequests:
            raise HTTPException(429, "too many sign-in emails; try again in an hour")
        base = (public_url or str(request.base_url)).rstrip("/")
        app.state.mailer.send(
            mail.sign_in_email(email, f"{base}/login?token={req.token}", req.code)
        )
        return {"sent": True}

    @app.post("/api/auth/verify")
    def verify_login(body: LoginVerifyIn, request: Request, response: Response):
        """Sign in with the emailed link's token, or the email + 6-digit code."""
        if body.token:
            email = accounts.redeem_token(body.token)
        elif body.email and body.code:
            norm = normalize_email(body.email)
            email = accounts.redeem_code(norm, body.code) if norm else None
        else:
            raise HTTPException(422, "send the link's token, or your email and the code")
        if email is None:
            raise HTTPException(401, "that link or code has expired or was already used")
        user = accounts.ensure_user(email)
        sid = accounts.create_session(user["id"], request.headers.get("user-agent"))
        response.set_cookie(
            SESSION_COOKIE,
            sid,
            max_age=SESSION_TTL,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https",
        )
        return me_out(user)

    @app.get("/api/discogs")
    def discogs_status(user: CurrentUser):
        return {
            "configured": dga.configured(),
            "link": links.get(user["id"]),
            "wants": len(links.wants(user["id"])),
        }

    @app.post("/api/discogs/connect")
    def discogs_connect(request: Request, user: CurrentUser):
        """Start linking: returns the Discogs page to send the user to."""
        base = (public_url or str(request.base_url)).rstrip("/")
        try:
            token, secret, url = discogs_api().request_token(f"{base}/api/discogs/callback")
        except dga.DiscogsError as e:
            raise HTTPException(502, str(e))
        links.save_pending(user["id"], token, secret)
        return {"authorize_url": url}

    @app.get("/api/discogs/callback", include_in_schema=False)
    def discogs_callback(
        user: CurrentUser,
        oauth_token: str = "",
        oauth_verifier: str = "",
        denied: str = "",
    ):
        """Discogs sends the user back here. Finish linking, then import."""
        secret = links.take_pending(user["id"], oauth_token or denied)
        if denied or not oauth_verifier or secret is None:
            return RedirectResponse("/settings?discogs=cancelled", status_code=303)
        try:
            api = discogs_api()
            token, token_secret = api.access_token(oauth_token, secret, oauth_verifier)
            username = discogs_api(token, token_secret).username()
        except (dga.DiscogsError, KeyError):
            return RedirectResponse("/settings?discogs=error", status_code=303)
        links.link(user["id"], username, token, token_secret)
        start_import(user["id"])
        return RedirectResponse("/settings?discogs=linked", status_code=303)

    @app.post("/api/discogs/import", status_code=202)
    def discogs_import(user: CurrentUser):
        if links.credentials(user["id"]) is None:
            raise HTTPException(409, "connect your Discogs account first")
        start_import(user["id"])
        return links.get(user["id"])

    @app.delete("/api/discogs", status_code=204)
    def discogs_unlink(user: CurrentUser):
        """Disconnect. Imported records and the wantlist stay."""
        links.unlink(user["id"])

    @app.get("/api/wants")
    def wantlist(user: CurrentUser):
        return links.wants(user["id"])

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, response: Response):
        sid = request.cookies.get(SESSION_COOKIE) or request.cookies.get(OLD_SESSION_COOKIE)
        if sid:
            accounts.end_session(sid)
        response.delete_cookie(SESSION_COOKIE)
        response.delete_cookie(OLD_SESSION_COOKIE)

    # -- collection ---------------------------------------------------------
    def with_artist_sort(items: list[dict]) -> list[dict]:
        """Each summary's `artist_sort` from the Discogs DB (null when unknown: the UI
        falls back to the artist as written, minus a leading "The")."""
        rid: dict[str, int] = {}
        for i in items:
            r = i.get("release_id") or i.get("album_release_id") or i.get("discogs_release_id")
            if r:
                rid[i["id"]] = r
        sorts = discogs.artist_sorts(list(rid.values()))
        for i in items:
            i["artist_sort"] = sorts.get(rid[i["id"]]) if i["id"] in rid else None
        return items

    @app.get("/api/items")
    def list_items(user: CurrentUser, status: str | None = None, ids: str | None = None):
        """ids: comma-separated item ids (batch scan polling its own records)."""
        wanted = [i for i in ids.split(",") if i] if ids else None
        return with_artist_sort(store.list_items(user["id"], status, ids=wanted))

    @app.get("/api/items/search")  # before /api/items/{item_id}, which would swallow it
    def search_items(user: CurrentUser, q: str, field: str | None = None):
        """Full-text search of your collection. `fields` counts matches per field
        (artist, album, song, ...) so the UI can offer to narrow to one."""
        if field is not None and field not in SEARCH_FIELDS:
            raise HTTPException(422, f"field must be one of {', '.join(SEARCH_FIELDS)}")
        items, counts = store.search(user["id"], q, field)
        return {"items": with_artist_sort(items), "fields": counts}

    @app.post("/api/items", status_code=201)
    def create_item(user: CurrentUser, body: NewItem | None = None):
        return store.create_item(user["id"], capture_mode=body.capture_mode if body else None)

    @app.get("/api/items/{item_id}")
    def get_item(item_id: str, user: CurrentUser):
        return with_extras(item_or_404(item_id, user), user)

    @app.patch("/api/items/{item_id}")
    def patch_item(item_id: str, patch: ItemPatch, user: CurrentUser):
        item = item_or_404(item_id, user)
        fields = patch.model_dump(exclude_unset=True)
        if isinstance(fields.get("purchase_date"), dt.date):
            fields["purchase_date"] = fields["purchase_date"].isoformat()
        if "runouts" in fields:
            typed = [
                {"side": r["side"], "text": r["text"].strip()}
                for r in fields.pop("runouts") or []
                if r["text"].strip()
            ]
            fields["runouts_json"] = json.dumps(typed, ensure_ascii=False) if typed else None
        if fields.get("status") not in (None, "draft", "confirmed", "unmatched"):
            raise HTTPException(422, "bad status")
        redo_level = False
        if "keep_level" in fields:
            keep = fields.pop("keep_level")
            level = item.get("level")
            if keep:
                if level not in ("album", "edition") or item.get("release_id"):
                    raise HTTPException(409, "only an album or edition can be kept")
                fields["level_by"] = record_level.YOU
                fields["level_note"] = f"Kept as this {level}: your pressing isn't in Discogs." + (
                    " Your runouts are on the record." if item.get("runouts") else ""
                )
            elif item.get("level_by") == record_level.YOU and not item.get("release_id"):
                fields["level_by"] = record_level.PHOTOS
                redo_level = True
        if fields.get("release_id") is not None:
            # copy display fields from Discogs so the collection lists without it
            try:
                rel = discogs.release(fields["release_id"])
            except NotBuilt as e:
                raise HTTPException(503, str(e))
            if rel is None:
                raise HTTPException(404, "release not found")
            fields.update(release_details(rel))
            fields.update(record_level.chosen(rel, record_level.YOU))
            fields.setdefault("status", "confirmed")
            level, basis = match_certainty(item.get("identify"), fields["release_id"])
            fields["match_basis"] = basis
            fields.setdefault("match_confidence", level)
            # An imported record checked against photos: did Discogs have the right pressing?
            if (
                item.get("source") == "discogs"
                and not item.get("verified_at")
                and item.get("identify")
            ):
                fields["verified_at"] = time.time()
                fields["audit_result"] = (
                    "confirmed"
                    if fields["release_id"] == item.get("discogs_release_id")
                    else "corrected"
                )
        updated = store.update_item(item_id, **fields)
        if redo_level and updated:
            apply_level(item_id, updated.get("identify") or {})  # back to what the photos say
            updated = store.get_item(item_id)
        return with_extras(updated, user) if updated else updated

    @app.delete("/api/items/{item_id}", status_code=204)
    def delete_item(item_id: str, user: CurrentUser):
        item_or_404(item_id, user)
        if not store.delete_item(item_id):
            raise HTTPException(404, "item not found")

    # -- photos -------------------------------------------------------------
    @app.post("/api/items/{item_id}/photos", status_code=201)
    async def upload_photo(
        item_id: str, user: CurrentUser, role: str = Form(...), file: UploadFile = File(...)
    ):
        item = item_or_404(item_id, user)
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
            # say why in the log: an empty upload (a photo lost on the phone) vs a format
            log.warning("photo upload rejected (%s, %d bytes): %s", role, len(data), e)
            raise HTTPException(422, str(e))
        if role in SINGLE_ROLES:
            for p in item["photos"]:
                if p["role"] == role:
                    store.delete_photo(p["id"])
        return store.add_photo(item_id, role, w, h, photo_id)

    @app.patch("/api/photos/{photo_id}")
    def patch_photo(photo_id: str, patch: PhotoPatch, user: CurrentUser):
        """Re-tag a photo, e.g. a runout taken for the wrong side."""
        photo_or_404(photo_id, user)
        if patch.role not in ROLES:
            raise HTTPException(422, f"role must be one of {', '.join(ROLES)}")
        photo = store.set_role(photo_id, patch.role)
        if photo is None:
            raise HTTPException(404, "photo not found")
        return photo

    @app.put("/api/photos/{photo_id}/crop")
    async def put_crop(photo_id: str, box: Box, user: CurrentUser):
        """Your crop (the original is kept). Replaces a suggested one and is never
        overwritten by later suggestions."""
        photo = photo_or_404(photo_id, user)
        b = normalize_box(box.model_dump())
        if b is None:
            raise HTTPException(422, "crop is too small")
        return await asyncio.to_thread(crop_photo, photo, b, box.kind, "user")

    @app.delete("/api/photos/{photo_id}/crop")
    async def delete_crop(photo_id: str, user: CurrentUser):
        """Back to the whole photo. Counts as your choice: suggestions won't re-crop it."""
        photo = photo_or_404(photo_id, user)
        return await asyncio.to_thread(crop_photo, photo, None, "other", "user")

    # -- group photos: several records in one shot --------------------------
    group_dir = store.photo_dir / "_groups"
    group_dir.mkdir(exist_ok=True)

    def group_files(gid: str) -> tuple[Path, Path, Path]:
        if not gid.isalnum():
            raise HTTPException(404, "group photo not found")
        return group_dir / f"{gid}.jpg", group_dir / f"{gid}_thumb.jpg", group_dir / f"{gid}.json"

    def group_out(gid: str, meta: dict) -> dict:
        return {
            "id": gid,
            "url": f"/photos/_groups/{gid}.jpg",
            "thumb": f"/photos/_groups/{gid}_thumb.jpg",
            **{k: v for k, v in meta.items() if k != "user_id"},
        }

    def group_meta(gid: str, user: dict) -> dict:
        full, _, meta_path = group_files(gid)
        if not full.exists() or not meta_path.exists():
            raise HTTPException(404, "group photo not found")
        meta = json.loads(meta_path.read_text())
        # group photos from before accounts have no user: they're the owner's
        if meta.get("user_id", owner["id"]) != user["id"]:
            raise HTTPException(404, "group photo not found")
        return meta

    @app.post("/api/groups", status_code=201)
    async def upload_group(
        user: CurrentUser,
        file: UploadFile = File(...),
        find: bool = True,
        want: Literal["cover", "label"] | None = None,
    ):
        """A photo of several records. Finds each one unless find=false: on the phone's
        photo locally (OpenCV, segment.py), and with Claude only when that isn't sure.
        want="label" for the discs photo. You check the boxes, then
        POST /api/groups/{id}/items creates the records."""
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "photo too large")
        gid = uuid.uuid4().hex[:12]
        full, thumb, meta_path = group_files(gid)
        try:
            w, h = await asyncio.to_thread(save_upload, data, full, thumb)
        except BadImage as e:
            raise HTTPException(422, str(e))
        meta: dict = {
            "user_id": user["id"],
            "width": w,
            "height": h,
            "records": [],
            "warning": None,
        }
        local = None
        if find:
            try:
                local = await asyncio.to_thread(segment.find, full, want)
            except Exception as e:  # odd photo: Claude or hand-drawn boxes still work
                log.warning("finding records locally failed for group %s: %s", gid, e)
        if local is not None and local.confident:
            meta["records"] = local.records
            meta["found_by"] = "photo"
        elif find and claude_on() and user.get("ai_consent_at"):
            try:
                found = await asyncio.to_thread(detect.detect, full, claude_client)
                meta["records"] = found.records
                log_calls(
                    f"group:{gid}",
                    [{"stage": "detect", "model": found.model, "usage": found.usage}],
                    user_id=user["id"],
                )
            except Exception as e:  # still usable: the local guess, or boxes by hand
                meta["records"] = local.records if local else []
                meta["warning"] = f"couldn't find the records automatically: {e}"
        elif local is not None and local.records:
            meta["records"] = local.records  # a guess: check the boxes
            meta["warning"] = "check the boxes: some may be off"
        elif find:
            meta["warning"] = "couldn't find the records on this photo; draw the boxes by hand"
        meta_path.write_text(json.dumps(meta))
        return group_out(gid, meta)

    @app.get("/api/groups/{gid}")
    def get_group(gid: str, user: CurrentUser):
        return group_out(gid, group_meta(gid, user))

    @app.post("/api/groups/{gid}/items", status_code=201)
    async def items_from_group(gid: str, body: GroupItems, user: CurrentUser):
        """One new record per box, each with its cut-outs: front (or label), back, and
        the side A / B labels when those were photographed. With read=true they're all
        read in one request for the batch."""
        group_meta(gid, user)
        if body.read:
            require_ai_consent(user)
        full, _, _ = group_files(gid)

        def other(g: str | None, boxes: list | None) -> tuple[Path | None, list]:
            if not g:
                return None, []
            group_meta(g, user)
            return group_files(g)[0], list(boxes or [])

        back_full, backs = other(body.back_group, body.back_boxes)
        label_full, labels = other(body.label_group, body.label_boxes)
        label_b_full, labels_b = other(body.label_b_group, body.label_b_boxes)

        async def cut(src: Path, item_id: str, box: dict, role: str) -> None:
            photo_id = uuid.uuid4().hex[:12]
            dest, thumb = store.photo_paths(item_id, photo_id)
            w, h = await asyncio.to_thread(cut_out, src, box, dest, thumb)
            store.add_photo(item_id, role, w, h, photo_id)

        created = []
        for n, box in enumerate(body.boxes):
            b = normalize_box(box.model_dump())
            if b is None:
                continue
            item = store.create_item(user["id"], capture_mode="quick")
            label = box.kind == "label"
            await cut(full, item["id"], b, "label_a" if label else "front")
            back = backs[n] if n < len(backs) else None
            bb = normalize_box(back.model_dump()) if back is not None else None
            if back_full is not None and bb is not None:
                # records out of their sleeves, flipped: the other side's label
                await cut(back_full, item["id"], bb, "label_b" if label else "back")
            if not label:  # a sleeve: its record's labels, from the label photos
                for src, boxes, role in (
                    (label_full, labels, "label_a"),
                    (label_b_full, labels_b, "label_b"),
                ):
                    lb = boxes[n] if n < len(boxes) else None
                    nb = normalize_box(lb.model_dump()) if lb is not None else None
                    if src is not None and nb is not None:
                        await cut(src, item["id"], nb, role)
            created.append(item["id"])
        if body.read and created:
            queue_read_batch(created)
        elif body.read_later and created:
            for i in created:
                store.update_item(i, touch=False, identify_state="waiting", identify_error=None)
            later = threading.Timer(READ_LATER_S + 5, read_stragglers)
            later.daemon = True
            later.start()
        return [store.get_item(i) for i in created]

    @app.post("/api/items/read")
    def read_batch(body: ReadBatch, user: CurrentUser):
        """Read a batch's covers and labels in one request, then match each record (in
        the background): the add flow calls this once the batch's photos are all up."""
        items = [item_or_404(i, user) for i in dict.fromkeys(body.ids)]
        ids = [it["id"] for it in items if it["photos"]]
        if ids and claude_on():
            require_ai_consent(user)
            queue_read_batch(ids)
        else:  # nothing to read, or reading is off: match on what there is
            for i in ids:
                queue_identify(i)
        return [store.get_item(i) for i in body.ids]

    def read_stragglers() -> None:
        """Batches the phone never finished (closed mid-way) are read anyway."""
        by_user: dict[str | None, list[str]] = {}
        for item_id, uid in store.waiting_reads(time.time() - READ_LATER_S):
            by_user.setdefault(uid, []).append(item_id)
        for uid, ids in by_user.items():
            owner_ok = not claude_on() or (accounts.user(uid or "") or {}).get("ai_consent_at")
            for start in range(0, len(ids), MAX_GROUP_RECORDS):
                chunk = ids[start : start + MAX_GROUP_RECORDS]
                if claude_on() and owner_ok:
                    queue_read_batch(chunk)
                else:
                    for i in chunk:
                        queue_identify(i)

    def strip_files(photo: dict) -> tuple[Path, Path]:
        d = store.photo_dir / photo["item_id"]
        return d / f"{photo['id']}_strip.jpg", d / f"{photo['id']}_stripc.jpg"

    def ensure_strip(photo: dict) -> tuple[Path, Path] | None:
        """The dead-wax photo straightened (and cleaned), made once and kept next to it.
        None when no label was found in it."""
        raw, clean = strip_files(photo)
        if not (raw.is_file() and clean.is_file()):
            full, _ = store.photo_paths(photo["item_id"], photo["id"])
            strip = deadwax.straighten(full)
            if strip is None:
                return None
            deadwax.save(strip, raw, clean)
        return raw, clean

    @app.get("/api/photos/{photo_id}/strip")
    async def photo_strip(photo_id: str, user: CurrentUser, clean: bool = True):
        """A dead-wax photo as a straight strip: the ring around the label unwrapped
        into rows, with the light evened out unless clean=false."""
        photo = photo_or_404(photo_id, user)
        if not photo["role"].startswith("runout"):
            raise HTTPException(404, "only dead-wax photos have a strip")
        files = await asyncio.to_thread(ensure_strip, photo)
        if files is None:
            raise HTTPException(422, "couldn't find the label: retake with the label centred")
        return FileResponse(
            files[1] if clean else files[0], headers={"Cache-Control": "private, max-age=86400"}
        )

    @app.post("/api/items/{item_id}/runout-check")
    async def check_runouts(item_id: str, user: CurrentUser):
        """Claude compares the dead-wax photos (straightened) with the runouts Discogs
        records for the pressings still in the running, and says which fit. Only when
        you ask: it's the one time dead wax is sent (runout_check.py)."""
        item = item_or_404(item_id, user)
        if not claude_on():
            raise HTTPException(503, "checking runouts needs ANTHROPIC_API_KEY")
        require_ai_consent(user)
        photos = [p for p in item["photos"] if p["role"].startswith("runout")]
        if not photos:
            raise HTTPException(422, "add photos of the dead wax first")
        r = item.get("identify") or {}
        ids = list(((r.get("level") or {}).get("release_ids")) or [])
        ids = ids or [c["id"] for c in (r.get("candidates") or [])[:20]]
        if item.get("release_id") and item["release_id"] not in ids:
            ids.insert(0, item["release_id"])
        if not ids:
            raise HTTPException(422, "match the record first")
        try:
            runouts = discogs.album_runouts(None, [], ids[:60])
        except NotBuilt as e:
            raise HTTPException(503, str(e))
        cands = runout_check.candidate_lines(runouts)
        if not cands:
            raise HTTPException(422, "Discogs records no runouts for these pressings")

        def strips() -> list[tuple[dict, np.ndarray]]:
            out = []
            for p in photos:
                files = ensure_strip(p)
                if files is not None:
                    out.append((p, deadwax.load(files[1])))
            return out

        made = await asyncio.to_thread(strips)
        if not made:
            raise HTTPException(422, "couldn't find the label in the dead-wax photos")
        sides = [f"side {p['role'].removeprefix('runout_').upper()}" for p, _ in made]
        try:
            got = await asyncio.to_thread(
                runout_check.check,
                [(side, img) for side, (_, img) in zip(sides, made)],
                cands,
                claude_client,
            )
        except Exception as e:
            raise HTTPException(502, f"checking the runouts failed: {e}")
        log_calls(
            item_id, [{"stage": "runout", "model": got.model, "usage": got.usage}], user["id"]
        )
        result = {
            "at": time.time(),
            "photos": [
                {
                    "photo_id": made[p["photo"]][0]["id"],
                    "side": made[p["photo"]][0]["role"].removeprefix("runout_").upper(),
                    "transcription": p.get("transcription", ""),
                    "legibility": p.get("legibility"),
                    "matches": [
                        {
                            "release_id": cands[m["candidate"]][0],
                            "description": cands[m["candidate"]][1],
                            "value": cands[m["candidate"]][2],
                            "fit": m.get("fit"),
                            "evidence": m.get("evidence", ""),
                        }
                        for m in p["matches"]
                    ],
                }
                for p in got.photos
            ],
            "release_ids": ids[:60],
        }
        current = store.get_item(item_id) or item
        store.save_identify(
            item_id, {**(current.get("identify") or {}), "runout_check": result}, touch=False
        )
        return result

    @app.delete("/api/photos/{photo_id}", status_code=204)
    def delete_photo(photo_id: str, user: CurrentUser):
        photo_or_404(photo_id, user)
        if not store.delete_photo(photo_id):
            raise HTTPException(404, "photo not found")

    @app.post("/api/items/{item_id}/identify")
    async def identify_item(
        item_id: str, user: CurrentUser, read: bool = False, background: bool = False
    ):
        """Match the record against the Discogs data — locally, no Claude call — from
        barcodes, the photos' stored reading and typed runouts. read=true first reads
        the photos with Claude (one request): for photos added since the covers were
        read, e.g. a label because the covers had no text. background=true returns at
        once (identify_state 'queued'); poll the item for the result."""
        item = item_or_404(item_id, user)
        if not item["photos"] and not item["runouts"]:
            raise HTTPException(422, "take some photos or type a runout first")
        if read:
            require_ai_consent(user)
        if background:
            if item.get("identify_state") not in ("queued", "running"):
                queue_identify(item_id, read)
            return store.get_item(item_id)
        await asyncio.to_thread(run_identify, item, read)
        return store.get_item(item_id)

    @functools.lru_cache(maxsize=64)
    def _album_runouts(master_id: int | None, catno_keys: tuple, release_ids: tuple) -> list:
        return discogs.album_runouts(master_id, list(catno_keys), list(release_ids))

    def album_runouts(item: dict) -> list | None:
        """(release_id, description, value) runouts of the album the record was matched
        to: its master's vinyl pressings, narrowed to the catalog number read off the
        covers when that leaves a few. None until there's a match."""
        r = item.get("identify") or {}
        cands = r.get("candidates") or []
        if not cands:
            return None
        catnos = Evidence.from_extraction(r.get("extraction")).catnos
        keys = tuple(sorted({k for c in catnos if (k := N.catno_key(c))}))
        try:
            return _album_runouts(
                cands[0].get("master_id"), keys, tuple(c["id"] for c in cands[:30])
            )
        except NotBuilt:
            return None

    @app.post("/api/items/{item_id}/answer")
    def answer_question(item_id: str, answer: Answer, user: CurrentUser):
        """Answer the open question about the record in hand (or undo the last answer).
        Questions come from the Discogs data, so answering just narrows the candidates:
        no Claude call. A runout picked from the options is saved on the record like one
        you typed; undoing takes it back off."""
        item = item_or_404(item_id, user)
        result = item.get("identify") or {}
        state = result.get("narrow")
        cands = result.get("candidates") or []
        typed = list(item.get("runouts") or [])
        if answer.undo:
            if not state or not state.get("answers"):
                raise HTTPException(409, "nothing to undo")
            taken_back = state["answers"][-1].get("runout")
            if taken_back in typed:
                typed.remove(taken_back)
                store.update_item(
                    item_id, runouts_json=json.dumps(typed, ensure_ascii=False) or None
                )
            result["narrow"] = pressings.undo(cands, state, readings_of({**item, "runouts": typed}))
            store.save_identify(item_id, result)
            return store.get_item(item_id)
        if not state or not state.get("question"):
            raise HTTPException(409, "no open question")
        if answer.option is not None and not 0 <= answer.option < len(state["question"]["options"]):
            raise HTTPException(422, "bad option")
        result["narrow"] = pressings.answer(cands, state, answer.option, readings_of(item))
        picked = result["narrow"]["answers"][-1].get("runout")
        if picked and picked not in typed:
            # the runout you picked documents the record, like one you typed
            store.update_item(
                item_id, runouts_json=json.dumps([*typed, picked], ensure_ascii=False)
            )
        store.save_identify(item_id, result)
        return store.get_item(item_id)

    @app.get("/api/items/{item_id}/runout-suggestions")
    def runout_suggestions(
        item_id: str, user: CurrentUser, text: str = "", side: str | None = None
    ):
        """Known Discogs runouts closest to what's being typed, among the pressings of
        the album the covers were matched to. ready=false until the record has been
        matched (the covers are still being read, or nothing was found)."""
        item = item_or_404(item_id, user)
        if side is not None and side not in runout_match.SIDES:
            raise HTTPException(422, "bad side")
        known = album_runouts(item)
        if known is None:
            return {"ready": False, "suggestions": []}
        return {"ready": True, "suggestions": runout_match.suggest(known, side, text[:200])}

    # -- settings, stats, report --------------------------------------------
    @app.get("/api/settings")
    def get_settings(user: CurrentUser):
        return store.settings(user["id"])

    @app.patch("/api/settings")
    def patch_settings(patch: SettingsPatch, user: CurrentUser):
        before = store.preferred_countries(user["id"])
        out = store.update_settings(user["id"], **patch.model_dump(exclude_none=True))
        if store.preferred_countries(user["id"]) != before:
            relevel(user["id"])  # the records the photos placed, with the new preference
        return out

    def relevel(user_id: str) -> None:
        """Work out again the level of each record the photos placed (not your picks),
        from its stored identification: local, no Claude."""
        preferred = store.preferred_countries(user_id)
        for summary in store.list_items(user_id):
            item = store.get_item(summary["id"])
            result = (item or {}).get("identify")
            if not item or not result or not record_level.recomputable(item):
                continue
            lvl = levels.assess(
                result.get("candidates") or [],
                printed_country=(result.get("extraction") or {}).get("country"),
                readings=readings_of(item),
                preferred=preferred,
            )
            store.save_identify(item["id"], {**result, "level": lvl}, touch=False)
            apply_level(item["id"], {"level": lvl})

    @app.get("/api/stats/costs")
    def cost_stats(user: CurrentUser):
        """What identification has cost so far, per record: the numbers scan-plan
        prices get set from. Your own scans (with auth off: everything)."""
        return costs.report(store.api_calls(user["id"]))

    @app.get("/api/report.pdf")
    def collection_report(user: CurrentUser):
        items = [store.get_item(i["id"]) for i in store.list_items(user["id"])]
        pdf = report.build(
            [i for i in items if i is not None],
            store.settings(user["id"])["currency"],
            photo_path,
            discogs,
        )
        name = f"collection-report-{dt.date.today().isoformat()}.pdf"
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/photos/{folder}/{name}", include_in_schema=False)
    def photo_file(folder: str, name: str, user: CurrentUser):
        """Photo files, only to their owner (they used to be a public static folder)."""
        if not PHOTO_NAME.match(name) or not (folder.isalnum() or folder == "_groups"):
            raise HTTPException(404, "not found")
        if folder == "_groups":
            group_meta(name.split("_")[0].removesuffix(".jpg"), user)
        elif store.owner_of(folder) != user["id"]:
            raise HTTPException(404, "not found")
        path = store.photo_dir / folder / name
        if not path.is_file():
            raise HTTPException(404, "not found")
        # private: never cached by a shared proxy. Crops/thumbs carry ?v= when they change.
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    # -- Discogs ------------------------------------------------------------
    @app.get("/api/search")
    def search(user: CurrentUser, q: str, vinyl_only: bool = True):
        try:
            return discogs.search(q, vinyl_only=vinyl_only)
        except NotBuilt as e:
            raise HTTPException(503, str(e))

    @app.get("/api/releases/{release_id}")
    def release(release_id: int, user: CurrentUser):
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

    # Last, once everything a job might use exists: resume runs interrupted by a restart,
    for pending in store.pending_identify():
        # a run cut off before its photos were read reads them now (consent permitting)
        it = store.get_item(pending)
        unread = bool(it and it["photos"] and not (it.get("identify") or {}).get("extraction"))
        queue_identify(pending, read=unread and claude_on())
    # then read batches left waiting (after the resume: these become queued too), now
    # and again once the young ones are due
    read_stragglers()
    later = threading.Timer(READ_LATER_S + 5, read_stragglers)
    later.daemon = True
    later.start()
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


def _fill_levels(store: Store, discogs: DiscogsDB) -> None:
    """Records saved before levels existed (docs/plan-covers-first, step 2): a chosen
    release is a pressing (yours, or Discogs's when imported and unchecked); a draft with
    an identification gets the level it supports, worked out locally from the stored
    result (no Claude). Skipped while the Discogs DB isn't built."""
    todo = store.missing_levels()
    if not todo or not discogs.available():
        return
    for item_id in todo:
        item = store.get_item(item_id)
        if item is None:
            continue
        try:
            if item["release_id"]:
                rel = discogs.release(item["release_id"])
                imported = item.get("source") == "discogs" and not item.get("verified_at")
                by = record_level.DISCOGS if imported else record_level.YOU
                fields = (
                    record_level.chosen(rel, by)
                    if rel
                    else {"level": "pressing", "level_by": by, "level_note": ""}
                )
            elif item["status"] == "unmatched":
                fields = {"level_note": ""}
            else:
                result = item["identify"] or {}
                lvl = result.get("level") or levels.assess(
                    result.get("candidates") or [],
                    printed_country=(result.get("extraction") or {}).get("country"),
                    readings=readings_of(item),
                    preferred=store.preferred_countries(item.get("user_id")),
                )
                fields = record_level.from_identification(lvl, discogs)
                fields.setdefault("level_note", "")
        except (NotBuilt, sqlite3.Error):
            return  # DB missing or mid-rebuild; try again next start
        store.update_item(item_id, touch=False, **fields)


app = create_app()
