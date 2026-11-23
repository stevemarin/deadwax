"""Connect a Discogs account and import its collection and wantlist (Phase 1).

The one exception to "no live Discogs data" (CLAUDE.md): with the user's permission
(OAuth 1.0a), read *their own* collection and wantlist release ids. Everything else
about those releases still comes from the monthly dump; only releases newer than the
dump fall back to the summary Discogs sends with each entry.

Discogs only issues full-access tokens, so they're stored encrypted (Fernet, key from
DEADWAX_SECRET_KEY or data/secret.key) and used only to read.

Endpoints are those used by the community `python3-discogs-client` (discogs.com's
own docs refuse automated reads): request_token / authorize / access_token,
/oauth/identity, /users/{u}/collection/folders/0/releases (folder 0 = all),
/users/{u}/wants. One request at a time, honouring the rate-limit headers.

Env: DISCOGS_CONSUMER_KEY, DISCOGS_CONSUMER_SECRET (register the app at
discogs.com/settings/developers), DEADWAX_SECRET_KEY (optional).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from oauthlib import oauth1

from .db import Database

API = "https://api.discogs.com"
AUTHORIZE_URL = "https://www.discogs.com/oauth/authorize"
USER_AGENT = "DeadwaxApp/0.1"  # Discogs requires one; no user details in it
PER_PAGE = 100
PENDING_TTL = 30 * 60  # an unfinished "connect" is forgotten after this

SCHEMA = """
CREATE TABLE IF NOT EXISTS discogs_links (
    user_id     TEXT PRIMARY KEY,
    username    TEXT NOT NULL,
    token_enc   TEXT NOT NULL,                   -- encrypted OAuth token and secret
    secret_enc  TEXT NOT NULL,
    linked_at   {FLOAT} NOT NULL,
    import_state TEXT,                           -- running | done | failed
    import_error TEXT,
    import_progress TEXT,                        -- JSON counts
    last_import_at {FLOAT}
);
CREATE TABLE IF NOT EXISTS discogs_pending (
    token       TEXT PRIMARY KEY,                -- request token (not secret by itself)
    secret_enc  TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    created_at  {FLOAT} NOT NULL
);
CREATE TABLE IF NOT EXISTS wants (
    user_id     TEXT NOT NULL,
    release_id  INTEGER NOT NULL,
    master_id   INTEGER,
    artist      TEXT,
    title       TEXT,
    year        INTEGER,
    label       TEXT,
    catno       TEXT,
    added_at    {FLOAT},
    PRIMARY KEY (user_id, release_id)
);
CREATE INDEX IF NOT EXISTS ix_wants_master ON wants(user_id, master_id);
"""


class NotConfigured(RuntimeError):
    pass


class DiscogsError(RuntimeError):
    pass


def configured() -> bool:
    return bool(
        os.environ.get("DISCOGS_CONSUMER_KEY") and os.environ.get("DISCOGS_CONSUMER_SECRET")
    )


# -- token encryption -------------------------------------------------------------
def load_key(data_dir: Path) -> bytes:
    """DEADWAX_SECRET_KEY, else a key file made on first use (data/ is never committed).
    Losing the key only means reconnecting Discogs."""
    env = os.environ.get("DEADWAX_SECRET_KEY")
    if env:
        return env.encode()
    path = data_dir / "secret.key"
    if not path.exists():
        data_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(Fernet.generate_key())
        path.chmod(0o600)
    return path.read_bytes().strip()


# -- HTTP -------------------------------------------------------------------------------
class DiscogsAPI:
    """Signed requests for one user (or for the sign-in handshake)."""

    def __init__(
        self,
        consumer_key: str,
        consumer_secret: str,
        token: str | None = None,
        secret: str | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ):
        self.key, self.consumer_secret = consumer_key, consumer_secret
        self.token, self.secret = token, secret
        self.http = httpx.Client(
            transport=transport, timeout=30, headers={"User-Agent": USER_AGENT}
        )
        self.sleep = sleep

    def _signed(self, method: Literal["GET", "POST"], url: str, **oauth) -> httpx.Response:
        client = oauth1.Client(
            self.key,
            client_secret=self.consumer_secret,
            resource_owner_key=oauth.pop("token", self.token),
            resource_owner_secret=oauth.pop("secret", self.secret),
            **oauth,
        )
        for attempt in range(4):
            _, headers, _ = client.sign(url, http_method=method)
            resp = self.http.request(method, url, headers=headers)
            if resp.status_code != 429:
                break
            self.sleep(min(60, 2 ** (attempt + 2)))  # rate limited: back off
        if resp.status_code >= 400:
            raise DiscogsError(f"Discogs said {resp.status_code} for {url.split('?')[0]}")
        # stay under the limit: slow down when nearly out of requests this minute
        remaining = resp.headers.get("X-Discogs-Ratelimit-Remaining")
        if remaining is not None and remaining.isdigit() and int(remaining) < 5:
            self.sleep(10)
        return resp

    def request_token(self, callback_url: str) -> tuple[str, str, str]:
        """(token, secret, authorize_url) to send the user to."""
        resp = self._signed(
            "POST", f"{API}/oauth/request_token", token=None, secret=None, callback_uri=callback_url
        )
        qs = dict(parse_qsl(resp.text))
        token, secret = qs["oauth_token"], qs["oauth_token_secret"]
        return token, secret, f"{AUTHORIZE_URL}?{urlencode({'oauth_token': token})}"

    def access_token(self, token: str, secret: str, verifier: str) -> tuple[str, str]:
        resp = self._signed(
            "POST", f"{API}/oauth/access_token", token=token, secret=secret, verifier=verifier
        )
        qs = dict(parse_qsl(resp.text))
        return qs["oauth_token"], qs["oauth_token_secret"]

    def username(self) -> str:
        return self._signed("GET", f"{API}/oauth/identity").json()["username"]

    def _pages(self, path: str, key: str) -> Iterator[tuple[dict, int]]:
        """(entry, total entries) for every entry of a paginated list."""
        page = 1
        while True:
            data = self._signed("GET", f"{API}{path}?page={page}&per_page={PER_PAGE}").json()
            total = data.get("pagination", {}).get("items", 0)
            for entry in data.get(key, []):
                yield entry, total
            if page >= data.get("pagination", {}).get("pages", 1):
                return
            page += 1

    def collection(self, username: str) -> Iterator[tuple[dict, int]]:
        return self._pages(f"/users/{username}/collection/folders/0/releases", "releases")

    def wantlist(self, username: str) -> Iterator[tuple[dict, int]]:
        return self._pages(f"/users/{username}/wants", "wants")


# -- what a Discogs entry says about its release ---------------------------------------
@dataclass
class Summary:
    release_id: int
    master_id: int | None
    artist: str | None
    title: str | None
    year: int | None
    label: str | None
    catno: str | None


def summary(entry: dict) -> Summary:
    """From the `basic_information` Discogs sends with collection/want entries."""
    b = entry.get("basic_information") or {}
    artists = " ".join(
        f"{a.get('name', '')} {a.get('join', '')}".strip() for a in b.get("artists") or []
    ).strip(" ,&")
    labels = b.get("labels") or [{}]
    return Summary(
        release_id=int(entry.get("id") or b.get("id") or 0),
        master_id=b.get("master_id") or None,
        artist=artists or None,
        title=b.get("title"),
        year=b.get("year") or None,
        label=labels[0].get("name"),
        catno=labels[0].get("catno"),
    )


# -- storage -------------------------------------------------------------------------------
class DiscogsLinks:
    def __init__(self, db: Database, key: bytes):
        self.db = db
        self.fernet = Fernet(key)
        with db.connect() as con:
            con.script(SCHEMA)

    def _enc(self, s: str) -> str:
        return self.fernet.encrypt(s.encode()).decode()

    def _dec(self, s: str) -> str:
        return self.fernet.decrypt(s.encode()).decode()

    # handshake
    def save_pending(self, user_id: str, token: str, secret: str) -> None:
        now = time.time()
        with self.db.connect() as con:
            con.execute("DELETE FROM discogs_pending WHERE created_at < ?", (now - PENDING_TTL,))
            con.execute(
                "INSERT INTO discogs_pending(token, secret_enc, user_id, created_at) VALUES (?, ?, ?, ?)",
                (token, self._enc(secret), user_id, now),
            )

    def take_pending(self, user_id: str, token: str) -> str | None:
        """The request token's secret, if this user started this handshake (once)."""
        with self.db.connect() as con:
            row = con.execute(
                "SELECT secret_enc FROM discogs_pending WHERE token=? AND user_id=? AND created_at > ?",
                (token, user_id, time.time() - PENDING_TTL),
            ).fetchone()
            con.execute("DELETE FROM discogs_pending WHERE token=?", (token,))
        return self._dec(row["secret_enc"]) if row else None

    # links
    def link(self, user_id: str, username: str, token: str, secret: str) -> None:
        with self.db.connect() as con:
            con.execute("DELETE FROM discogs_links WHERE user_id=?", (user_id,))
            con.execute(
                "INSERT INTO discogs_links(user_id, username, token_enc, secret_enc, linked_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, username, self._enc(token), self._enc(secret), time.time()),
            )

    def get(self, user_id: str) -> dict | None:
        """The link without its secrets (for the API)."""
        with self.db.connect() as con:
            row = con.execute(
                "SELECT username, linked_at, import_state, import_error, import_progress, "
                "last_import_at FROM discogs_links WHERE user_id=?",
                (user_id,),
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["import_progress"] = json.loads(d["import_progress"] or "null")
        return d

    def credentials(self, user_id: str) -> tuple[str, str, str] | None:
        """(username, token, secret), or None if not linked or the key changed."""
        with self.db.connect() as con:
            row = con.execute(
                "SELECT username, token_enc, secret_enc FROM discogs_links WHERE user_id=?",
                (user_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return row["username"], self._dec(row["token_enc"]), self._dec(row["secret_enc"])
        except InvalidToken:
            return None

    def set_import(self, user_id: str, state: str, progress: dict | None = None, error=None):
        with self.db.connect() as con:
            con.execute(
                "UPDATE discogs_links SET import_state=?, import_progress=?, import_error=?, "
                "last_import_at=CASE WHEN ? = 'done' THEN ? ELSE last_import_at END "
                "WHERE user_id=?",
                (
                    state,
                    json.dumps(progress) if progress else None,
                    error,
                    state,
                    time.time(),
                    user_id,
                ),
            )

    def unlink(self, user_id: str) -> None:
        """Forget the connection. Imported records and the wantlist stay yours."""
        with self.db.connect() as con:
            con.execute("DELETE FROM discogs_links WHERE user_id=?", (user_id,))
            con.execute("DELETE FROM discogs_pending WHERE user_id=?", (user_id,))

    def delete_user(self, user_id: str) -> None:
        """Account deletion: the connection and the wantlist."""
        self.unlink(user_id)
        with self.db.connect() as con:
            con.execute("DELETE FROM wants WHERE user_id=?", (user_id,))

    # wantlist
    def replace_wants(self, user_id: str, wants: list[Summary], added: dict[int, float]) -> None:
        """The wantlist as Discogs has it now (removed wants go)."""
        with self.db.connect() as con:
            con.execute("DELETE FROM wants WHERE user_id=?", (user_id,))
            for w in wants:
                con.execute(
                    "INSERT INTO wants(user_id, release_id, master_id, artist, title, year, label, "
                    "catno, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (
                        user_id,
                        w.release_id,
                        w.master_id,
                        w.artist,
                        w.title,
                        w.year,
                        w.label,
                        w.catno,
                        added.get(w.release_id),
                    ),
                )

    def wants(self, user_id: str) -> list[dict]:
        with self.db.connect() as con:
            return [
                dict(r)
                for r in con.execute(
                    "SELECT release_id, master_id, artist, title, year, label, catno, added_at "
                    "FROM wants WHERE user_id=? ORDER BY artist, title",
                    (user_id,),
                )
            ]

    def wanted(self, user_id: str, release_id: int | None, master_id: int | None) -> dict | None:
        """How a release relates to the wantlist: this exact release, or another
        pressing of a wanted album (same master)."""
        with self.db.connect() as con:
            if release_id is not None:
                row = con.execute(
                    "SELECT * FROM wants WHERE user_id=? AND release_id=?", (user_id, release_id)
                ).fetchone()
                if row:
                    return {"match": "release", "want": _want_out(row)}
            if master_id:
                row = con.execute(
                    "SELECT * FROM wants WHERE user_id=? AND master_id=? ORDER BY release_id",
                    (user_id, master_id),
                ).fetchone()
                if row:
                    return {"match": "master", "want": _want_out(row)}
        return None


def _want_out(row) -> dict:
    return {
        k: row[k] for k in ("release_id", "master_id", "artist", "title", "year", "label", "catno")
    }


def parse_date(s: str | None) -> float | None:
    """Discogs dates like 2019-05-03T12:00:00-07:00 -> Unix time."""
    if not s:
        return None
    import datetime as dt

    try:
        return dt.datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None
