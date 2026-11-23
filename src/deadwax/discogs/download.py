"""List and download monthly dumps from data.discogs.com, verifying SHA-256.

The server ignores Range requests, so an interrupted download restarts from
zero. Files are written to '<name>.part' and renamed only after the checksum
matches; a file that's already present and verified is skipped.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from tqdm import tqdm

BASE = "https://data.discogs.com/"
KINDS = ("labels", "artists", "masters", "releases")
_LINK = re.compile(r"\?download=(data%2F(\d{4})%2Fdiscogs_(\d{8})_(\w+)\.(xml\.gz|txt))")


@dataclass(frozen=True)
class DumpFile:
    date: str  # 'YYYYMMDD'
    kind: str  # 'releases' | ... | 'CHECKSUM'
    filename: str
    url: str


def _client() -> httpx.Client:
    return httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(60.0, read=300.0),
        headers={"User-Agent": "vinyl-collection-ingest/0.1"},
    )


def list_dumps(year: int | None = None) -> dict[str, list[DumpFile]]:
    """date -> files available. Defaults to the latest year folder that has dumps."""
    with _client() as c:
        years = (
            [year]
            if year
            else sorted(
                {
                    int(y)
                    for y in re.findall(
                        r"prefix=data%2F(\d{4})%2F", c.get(BASE, params={"prefix": "data/"}).text
                    )
                },
                reverse=True,
            )
        )
        for y in years:
            html = c.get(BASE, params={"prefix": f"data/{y}/"}).text
            out: dict[str, list[DumpFile]] = {}
            for enc, _yy, date, kind, ext in _LINK.findall(html):
                filename = f"discogs_{date}_{kind}.{ext}"
                out.setdefault(date, []).append(
                    DumpFile(date, kind, filename, f"{BASE}?download={enc}")
                )
            if out:
                return dict(sorted(out.items()))
    return {}


def latest_date() -> str:
    dumps = list_dumps()
    complete = [d for d, files in dumps.items() if {f.kind for f in files} >= {*KINDS, "CHECKSUM"}]
    if not complete:
        raise RuntimeError("no complete dump found")
    return complete[-1]


def _file_for(date: str, kind: str) -> DumpFile:
    ext = "txt" if kind == "CHECKSUM" else "xml.gz"
    name = f"discogs_{date}_{kind}.{ext}"
    return DumpFile(date, kind, name, f"{BASE}?download=data%2F{date[:4]}%2F{name}")


def fetch_checksums(date: str, dest: Path) -> dict[str, str]:
    f = _file_for(date, "CHECKSUM")
    path = dest / f.filename
    if not path.exists():
        with _client() as c:
            r = c.get(f.url)
            r.raise_for_status()
            path.write_bytes(r.content)
    sums = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2:
            sums[parts[1]] = parts[0].lower()
    return sums


def sha256_file(path: Path, chunk: int = 1 << 22) -> str:
    h = hashlib.sha256()
    with (
        open(path, "rb") as fh,
        tqdm(
            total=path.stat().st_size,
            unit="B",
            unit_scale=True,
            desc=f"verify {path.name}",
            leave=False,
        ) as bar,
    ):
        while data := fh.read(chunk):
            h.update(data)
            bar.update(len(data))
    return h.hexdigest()


def download(date: str, dest: Path, kinds: tuple[str, ...] = KINDS, retries: int = 3) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    sums = fetch_checksums(date, dest)
    paths = []
    for kind in kinds:
        f = _file_for(date, kind)
        path = dest / f.filename
        expected = sums.get(f.filename)
        if expected is None:
            raise RuntimeError(f"{f.filename} not listed in checksum file")
        if path.exists():
            if sha256_file(path) == expected:
                print(f"✓ {f.filename} already downloaded")
                paths.append(path)
                continue
            path.unlink()
        attempt = 0
        while True:
            try:
                _stream_to(f.url, path, expected)
                break
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    # Rate limited: wait as long as the server asks. Doesn't count
                    # as a failed attempt, and never retry sooner than told.
                    wait = int(e.response.headers.get("retry-after", "600")) + 30
                    print(
                        f"  rate limited; waiting {wait // 60} min "
                        f"(until {time.strftime('%H:%M', time.localtime(time.time() + wait))})",
                        flush=True,
                    )
                    time.sleep(wait)
                    continue
                attempt += 1
                print(f"  attempt {attempt} failed: {e}", flush=True)
                if attempt >= retries:
                    raise
                time.sleep(60 * attempt)
            except (httpx.TransportError, ChecksumError) as e:
                attempt += 1
                print(f"  attempt {attempt} failed: {e}", flush=True)
                if attempt >= retries:
                    raise
                time.sleep(60 * attempt)
        paths.append(path)
    return paths


class ChecksumError(Exception):
    pass


def _stream_to(url: str, path: Path, expected: str) -> None:
    part = path.with_name(path.name + ".part")
    h = hashlib.sha256()
    with _client() as c, c.stream("GET", url) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0)) or None
        with (
            open(part, "wb") as fh,
            tqdm(total=total, unit="B", unit_scale=True, desc=path.name) as bar,
        ):
            for data in r.iter_raw(1 << 20):
                fh.write(data)
                h.update(data)
                bar.update(len(data))
    if h.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise ChecksumError(f"{path.name}: sha256 mismatch")
    part.rename(path)
