# Deadwax

Photograph your records, match them against the Discogs data dump, build your collection.

![Deadwax collection view: album covers in a grid, each badged Album, Edition or Pressing, with filters by level and an Add records button](docs/images/screenshot.png)

Planned pieces: **data ingest** (this part, done) → match API (FastAPI) → photo
extraction (barcode decode + Claude vision) → mobile web app.

## App

```bash
make install          # Python + web deps
make dev              # dev: UI http://localhost:5173 (hot reload) + API :8000
make start            # background: build UI, serve on http://localhost:8000 (API behind it)
make stop
```

- Backend: FastAPI (`src/deadwax/api/`). Your collection lives in `data/collection.sqlite`
  and `data/photos/` — separate from the Discogs DB, so monthly rebuilds never touch it.
  Uploaded photos are rotated per EXIF, re-encoded without metadata (no GPS), and
  kept at full resolution plus a thumbnail.
- Front-end: Next.js + React + TypeScript (`web/`), mobile-first, installable to the iPhone
  home screen (Share → Add to Home Screen). Next forwards `/api` and `/photos` to FastAPI,
  so the browser talks to one origin. Browser tests: `make web-e2e` (Playwright).
- Flow today: guided capture (front, back, labels, extra sides, gatefold, runouts) →
  manual Discogs search (barcode / catno / artist + title) → confirm. Automatic
  identification from the photos is the next piece.

**Phone access.** WSL2 is behind NAT, so the phone can't reach it directly. Easiest
for "from anywhere": install Tailscale in WSL and the phone, then
`sudo tailscale serve --bg 8000` → `https://<machine>.<tailnet>.ts.net` (HTTPS, private
to your devices). Same-Wi-Fi alternative: set `networkingMode=mirrored` in
`%UserProfile%\.wslconfig`, restart WSL, mallow port 8000 in Windows Firewall, and open
`http://<windows-lan-ip>:8000`.

**Self-hosting.** To run it at home on a spare Linux machine (on at boot, reached through
Tailscale, nightly backups): [docs/deploy-laptop.md](docs/deploy-laptop.md).

**Sharing.** `make share` builds a read-only web page of your collection (no prices,
grades, notes or full-size photos) behind an unguessable link, for people who aren't on
your tailnet; `tailscale funnel` serves it. See
[docs/deploy-laptop.md](docs/deploy-laptop.md#6-sharing-your-collection-read-only).

## Discogs data

Monthly CC0 dumps from <https://data.discogs.com/> (releases ~10.6 GB gzipped,
plus masters, artists, labels). The dumps contain no images; matching uses
barcodes, catalog numbers, runout/matrix strings, label, artist, title.

```bash
make install          # uv sync
make list             # available dumps
make download         # latest month -> data/dumps/YYYYMMDD/ (sha256-verified)
make build            # -> data/db/discogs_YYYYMMDD.sqlite + data/db/current.sqlite symlink
make update           # download + build, for the monthly refresh
make start            # run `update` in the background (JOB=build etc.); make status / logs / stop
make sample           # quick partial build -> data/db/sample.sqlite
make stats
make help             # everything else
```

Variables: `DATE=20261101`, `KINDS="releases"`, `LIMIT=50000`, `WORKERS=8`.

Notes:

- data.discogs.com rate-limits aggressively (HTTP 429 with `Retry-After` ≈ 1 h). The
  downloader honors it and waits; don't run parallel downloads. Range requests
  aren't supported, so an interrupted file restarts.
- You can also drop files you downloaded yourself into `data/dumps/YYYYMMDD/`;
  they're checksum-verified and skipped.
- The build parses in a process pool, writes with one SQLite writer, builds
  indexes + an FTS5 index at the end, and atomically renames into place, so the
  previous month's DB stays usable until the new one is finished.

## Schema highlights (`src/deadwax/discogs/schema.py`)

Everything in the dump is kept. Matching-relevant parts:

| Table                      | Use                                                                                                                              |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `releases`                 | title, country, year, master_id, `is_vinyl`, `vinyl_discs`, `format_summary`                                                     |
| `release_labels.catno_key` | normalized catalog number (`SHVL-804` → `SHVL804`)                                                                               |
| `release_identifiers`      | barcodes (`value_key` = digits, leading zeros dropped so UPC/EAN agree) and per-side `Matrix / Runout` strings with descriptions |
| `release_companies`        | Pressed By / Mastered At / Lacquer Cut At — useful for pressing disambiguation                                                   |
| `release_tracks`           | positions (A1…D4) map label photos to discs/sides                                                                                |
| `release_fts`              | FTS5 over title, artists, labels, catnos, tracks (accent-insensitive)                                                            |

## Tests

```bash
make test
```

Fixtures in `tests/fixtures/` are real samples (artists, labels) plus hand-written
releases/masters covering sub-tracks, double LPs, mixed formats, barcodes, series.
