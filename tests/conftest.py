import gzip
import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
DATE = "20261101"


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

    from vinyl.discogs.build import build

    out = tmp_path_factory.mktemp("db") / "test.sqlite"
    build(dump_dir, DATE, out, workers=2)
    con = sqlite3.connect(out)
    yield con
    con.close()
