"""Accounts: users, email sign-in (a link and a 6-digit code), and sessions.

Sign-in is passwordless. Asking for a sign-in sends one email with both:
- a link, for when the email is opened where the app is;
- a 6-digit code, because an iPhone home-screen web app keeps its own cookies,
  separate from Safari: tapping the link signs Safari in, not the app. Typing the
  code into the app signs the app in.

Only hashes of link tokens, codes and session ids are stored, so a copy of the
database can't be turned into a session or a link. (A code is only 6 digits: its
hash could be brute-forced from a stolen copy, which is why requests expire in 15
minutes.) Codes allow a few wrong guesses, then the request is spent. Lives in the collection database (same file, own tables).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .db import Database

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    email       TEXT NOT NULL UNIQUE,            -- lower-cased
    created_at  {FLOAT} NOT NULL,
    last_login_at {FLOAT},
    ai_consent_at {FLOAT}                        -- agreed to photos going to Anthropic (NULL: not yet)
);
CREATE TABLE IF NOT EXISTS login_requests (
    token_hash  TEXT PRIMARY KEY,                -- the link's token
    email       TEXT NOT NULL,
    code_hash   TEXT NOT NULL,                   -- the 6-digit code, salted per request
    attempts    INTEGER NOT NULL DEFAULT 0,      -- wrong codes so far
    created_at  {FLOAT} NOT NULL,
    expires_at  {FLOAT} NOT NULL,
    used_at     {FLOAT}
);
CREATE INDEX IF NOT EXISTS ix_login_email ON login_requests(email, created_at);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash     TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    created_at  {FLOAT} NOT NULL,
    expires_at  {FLOAT} NOT NULL,
    last_seen_at {FLOAT} NOT NULL,
    user_agent  TEXT
);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);
"""

LOGIN_TTL = 15 * 60  # a sign-in email is good for 15 minutes
SESSION_TTL = 90 * 24 * 3600  # sliding: each use extends it
SESSION_TOUCH = 3600  # don't write last_seen on every request
MAX_CODE_ATTEMPTS = 5
MAX_REQUESTS_PER_HOUR = 5  # sign-in emails per address


@dataclass
class LoginRequest:
    email: str
    token: str  # goes in the link
    code: str  # 6 digits, typed into the app


# The owner account before DEADWAX_OWNER_EMAIL is set. ".invalid" can never receive mail,
# so nobody can sign in as it.
PLACEHOLDER_OWNER = "owner@deadwax.invalid"


class TooManyRequests(Exception):
    pass


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_email(email: str) -> str | None:
    """Lower-cased and trimmed, or None if it doesn't look like an address.
    Deliberately loose: the email itself is the real check."""
    e = email.strip().lower()
    local, _, domain = e.partition("@")
    if not local or "." not in domain or " " in e or len(e) > 254:
        return None
    return e


class Accounts:
    def __init__(self, db: Database | Path):
        """db: the collection database (a Path means a SQLite file there)."""
        self.db = db if isinstance(db, Database) else Database.sqlite(db)
        with self.db.connect() as con:
            if con.columns("users") and "ai_consent_at" not in con.columns("users"):
                con.execute(f"ALTER TABLE users ADD COLUMN ai_consent_at {con.type('FLOAT')}")
            con.script(SCHEMA)
        self.purge_expired()

    def purge_expired(self) -> None:
        """Forget spent sign-in requests and ended sessions (privacy: keep no more
        than needed). Requests are kept a day after expiry so the hourly rate
        limit still sees them."""
        now = time.time()
        with self.db.connect() as con:
            con.execute("DELETE FROM login_requests WHERE expires_at < ?", (now - 86400,))
            con.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))

    # -- users ------------------------------------------------------------------
    def user(self, user_id: str) -> dict | None:
        with self.db.connect() as con:
            row = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def user_by_email(self, email: str) -> dict | None:
        with self.db.connect() as con:
            row = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        return dict(row) if row else None

    def ensure_user(self, email: str) -> dict:
        """The user with this email, created if new (sign-in doubles as sign-up)."""
        found = self.user_by_email(email)
        if found:
            return found
        with self.db.connect() as con:
            con.execute(
                "INSERT INTO users(id, email, created_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (uuid.uuid4().hex, email, time.time()),
            )
        user = self.user_by_email(email)
        assert user is not None
        return user

    def set_ai_consent(self, user_id: str, consent: bool) -> dict | None:
        with self.db.connect() as con:
            con.execute(
                "UPDATE users SET ai_consent_at=? WHERE id=?",
                (time.time() if consent else None, user_id),
            )
        return self.user(user_id)

    def delete_user(self, user_id: str) -> None:
        """The account itself: sessions, pending sign-ins, the user row. (Their
        collection goes first: Store.delete_user_data.)"""
        user = self.user(user_id)
        if user is None:
            return
        with self.db.connect() as con:
            con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            con.execute("DELETE FROM login_requests WHERE email=?", (user["email"],))
            con.execute("DELETE FROM users WHERE id=?", (user_id,))

    # -- sign-in --------------------------------------------------------------------
    def request_login(self, email: str) -> LoginRequest:
        """A new link + code for `email` (already normalized). Raises TooManyRequests
        past MAX_REQUESTS_PER_HOUR, so the endpoint can't be used to spam someone."""
        self.purge_expired()
        now = time.time()
        with self.db.connect() as con:
            recent = con.execute(
                "SELECT count(*) FROM login_requests WHERE email=? AND created_at > ?",
                (email, now - 3600),
            ).scalar()
            if recent >= MAX_REQUESTS_PER_HOUR:
                raise TooManyRequests(email)
            token = secrets.token_urlsafe(32)
            code = f"{secrets.randbelow(1_000_000):06d}"
            con.execute(
                "INSERT INTO login_requests(token_hash, email, code_hash, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (_hash(token), email, _code_digest(_hash(token), code), now, now + LOGIN_TTL),
            )
        return LoginRequest(email=email, token=token, code=code)

    def redeem_token(self, token: str) -> str | None:
        """The email a link token signs in, once; None if unknown, used or expired."""
        now = time.time()
        with self.db.connect() as con:
            row = con.execute(
                "SELECT email FROM login_requests WHERE token_hash=? AND used_at IS NULL "
                "AND expires_at > ?",
                (_hash(token), now),
            ).fetchone()
            if row is None:
                return None
            con.execute(
                "UPDATE login_requests SET used_at=? WHERE token_hash=?", (now, _hash(token))
            )
        return row["email"]

    def redeem_code(self, email: str, code: str) -> str | None:
        """The email, if `code` matches one of its live requests. Each wrong guess
        counts against every live request for the address."""
        now = time.time()
        code = code.strip().replace(" ", "")
        with self.db.connect() as con:
            rows = con.execute(
                "SELECT token_hash, code_hash, attempts FROM login_requests "
                "WHERE email=? AND used_at IS NULL AND expires_at > ? AND attempts < ?",
                (email, now, MAX_CODE_ATTEMPTS),
            ).fetchall()
            for r in rows:
                if hmac.compare_digest(r["code_hash"], _code_digest(r["token_hash"], code)):
                    con.execute(
                        "UPDATE login_requests SET used_at=? WHERE token_hash=?",
                        (now, r["token_hash"]),
                    )
                    return email
            con.execute(
                "UPDATE login_requests SET attempts = attempts + 1 "
                "WHERE email=? AND used_at IS NULL AND expires_at > ?",
                (email, now),
            )
        return None

    # -- sessions ---------------------------------------------------------------------
    def create_session(self, user_id: str, user_agent: str | None = None) -> str:
        sid = secrets.token_urlsafe(32)
        now = time.time()
        with self.db.connect() as con:
            con.execute(
                "INSERT INTO sessions(id_hash, user_id, created_at, expires_at, last_seen_at, "
                "user_agent) VALUES (?, ?, ?, ?, ?, ?)",
                (_hash(sid), user_id, now, now + SESSION_TTL, now, (user_agent or "")[:200]),
            )
            con.execute("UPDATE users SET last_login_at=? WHERE id=?", (now, user_id))
        return sid

    def session_user(self, sid: str) -> dict | None:
        """The signed-in user for a session cookie, extending the session as it's used."""
        now = time.time()
        with self.db.connect() as con:
            row = con.execute(
                "SELECT s.last_seen_at, u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.id_hash=? AND s.expires_at > ?",
                (_hash(sid), now),
            ).fetchone()
            if row is None:
                return None
            if now - row["last_seen_at"] > SESSION_TOUCH:
                con.execute(
                    "UPDATE sessions SET last_seen_at=?, expires_at=? WHERE id_hash=?",
                    (now, now + SESSION_TTL, _hash(sid)),
                )
        user = dict(row)
        user.pop("last_seen_at")
        user.pop("id_hash", None)
        return user

    def end_session(self, sid: str) -> None:
        with self.db.connect() as con:
            con.execute("DELETE FROM sessions WHERE id_hash=?", (_hash(sid),))


def _code_digest(token_hash: str, code: str) -> str:
    """Salting with the request's token hash makes each request's code digest unique,
    so a stolen table can't be checked against all million codes at once."""
    return _hash(token_hash + ":" + code)
