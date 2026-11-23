import gzip
import os
import shutil
import uuid
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
DATE = "20261101"


# The app's own settings. `make` exports everything in .env, so without this a test
# run would sign in for real, or write to the real collection database.
APP_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "DEADWAX_AUTH",
    "DEADWAX_OWNER_EMAIL",
    "DEADWAX_DATABASE_URL",
    "DEADWAX_PUBLIC_URL",
    "DEADWAX_MAIL",
    "DEADWAX_DATA",
    "DEADWAX_DISCOGS",
    "DEADWAX_WEB_DIST",
    "DEADWAX_SECRET_KEY",
    "DEADWAX_RUNOUT_MODEL",
    "DEADWAX_RUNOUT_EFFORT",
    "DISCOGS_CONSUMER_KEY",
    "DISCOGS_CONSUMER_SECRET",
)


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """Tests never reach the real API or the real data: no .env settings leak in.
    Tests that need Claude inject a stand-in client."""
    for var in APP_ENV:
        monkeypatch.delenv(var, raising=False)


# `make test-pg`: the same suite on Postgres. Each test gets a fresh schema, and
# every app the test creates uses it (via DEADWAX_DATABASE_URL).
PG_URL = os.environ.get("DEADWAX_TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def collection_db(tmp_path, monkeypatch, no_real_claude):
    """The test's collection database (what create_app will use), for tests that
    need to reach in directly."""
    from deadwax.api.db import Database

    if not PG_URL:
        yield Database.sqlite(tmp_path / "collection.sqlite")
        return
    import psycopg

    schema = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(PG_URL, autocommit=True) as con:
        con.execute(f"CREATE SCHEMA {schema}")
    sep = "&" if "?" in PG_URL else "?"
    url = f"{PG_URL}{sep}options=-csearch_path%3D{schema}"
    monkeypatch.setenv("DEADWAX_DATABASE_URL", url)
    db = Database(url)
    try:
        yield db
    finally:
        Database.close_all()
        with psycopg.connect(PG_URL, autocommit=True) as con:
            con.execute(f"DROP SCHEMA {schema} CASCADE")


sqlite_only = pytest.mark.skipif(bool(PG_URL), reason="about upgrading old SQLite files")


@pytest.fixture(scope="session")
def dump_dir(tmp_path_factory) -> Path:
    """Fixture dumps as .xml.gz, the way the downloader leaves them."""
    d = tmp_path_factory.mktemp("dumps")
    for f in FIXTURES.iterdir():
        if f.name.endswith(".xml.gz"):
            shutil.copy(f, d / f.name)
        elif f.name.endswith(".xml"):
            with open(f, "rb") as src, gzip.open(d / (f.name + ".gz"), "wb") as dst:
                shutil.copyfileobj(src, dst)
    return d


@pytest.fixture(scope="session")
def db(dump_dir, tmp_path_factory):
    import sqlite3

    from deadwax.discogs.build import build

    out = tmp_path_factory.mktemp("db") / "test.sqlite"
    build(dump_dir, DATE, out, workers=2)
    con = sqlite3.connect(out)
    yield con
    con.close()
