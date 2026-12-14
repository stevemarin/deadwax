# Deadwax

Identify the exact pressing of a vinyl record from photos and what's etched in its dead
wax, and keep a catalogue of your collection.

![Deadwax collection view: album covers in a grid, each badged Album, Edition or Pressing, with filters by level and an Add records button](docs/images/screenshot.png)

One album can exist as hundreds of pressings: different countries, labels, plants,
mastering engineers, reissues. They often share a cover, so cover-art and barcode apps
stop at "which album". What tells pressings apart is small print: the catalogue number,
label details, and the matrix and runout codes etched in the dead wax (the blank vinyl
between the last track and the label).

Deadwax works from those. Photograph several records at once, and it finds each one in
the photo, reads the covers and labels, and matches them against a local copy of the
whole Discogs catalogue. Each record lands at the level the evidence supports: the
**album**, an **edition** (label, catalogue number, country), or the exact **pressing**.
Records short of a pressing can be refined on their own page: type the runout, or answer
up to three questions built from what differs between the remaining candidates.

**Status:** a working app I use for my own collection: 83 records so far, 24 identified
to the exact pressing, 51 to the edition and 8 to the album. It's mobile-first, used from
an iPhone home screen, and self-hosted on an old laptop. The longer-term plan is a
multi-user product, then an iOS app ([docs/ROADMAP.md](docs/ROADMAP.md)). There's no
accuracy evaluation set yet; building one is the next step on the roadmap.

## Engineering highlights

- **The whole Discogs catalogue, locally.** The monthly CC0 data dump (~11 GB gzipped
  XML) is parsed by a process pool feeding a single SQLite writer, with indexes and FTS5
  built at the end. Some single records are many MB, so chunking stays linear. The new
  database is swapped in atomically, so last month's keeps serving until it's done. The
  full build is ~50 GB; a thinned serving copy with 8.1M vinyl releases is 13 GB.
  ([src/deadwax/discogs/](src/deadwax/discogs/))
- **The model reads; it doesn't decide.** Claude Haiku reads every record's covers and
  labels in one request per batch, returning strict JSON-schema output. Matching,
  scoring and the refining questions are local and deterministic, with no model call.
  That keeps cost low, results reproducible, and makes a wrong match explainable.
  Measured so far: $0.18 of API cost for 103 records.
  ([src/deadwax/identify/](src/deadwax/identify/))
- **Scoring on what differs.** A first pass on the basics (catalogue number, label,
  title) finds the contenders. Runouts and pressing details are then scored only on the
  tokens that differ between those contenders (lacquer suffix, mastering house, plant
  marks), so details every candidate shares don't drown out the one that decides.
  ([match.py](src/deadwax/identify/match.py))
- **Typed input is noisy, and the matcher allows for it.** Look-alike characters fold
  (O/0, I/L/1), and one edit per token is tolerated. But not where one character is the
  whole difference: `-1` vs `-2` is a different pressing, and `5129A` vs `5129B` is a
  different side. ([runouts.py](src/deadwax/identify/runouts.py))
- **Computer vision before AI.** OpenCV finds the records in a group photo (Hough circles
  for discs; floor colour and texture plus long straight edges for touching covers).
  Claude is asked only when the boxes don't look right. Dead-wax photos are unwrapped
  from a ring into straight strips, with glare evened out, so the etching can be read.
  ([segment.py](src/deadwax/identify/segment.py),
  [deadwax.py](src/deadwax/identify/deadwax.py))
- **Privacy as code.** Photos are re-encoded without metadata (no GPS). Nothing goes to
  Anthropic without recorded consent, and background jobs check it again. Sign-in is
  passwordless email, and only hashes of tokens, codes and sessions are stored. Deletes
  leave tombstones for a future sync, and every Claude call is logged with its tokens and
  cost. The privacy page describes what the code does
  ([Privacy.tsx](web/src/views/Privacy.tsx)).
- **One codebase, two databases.** The collection runs on SQLite (single user) or
  Postgres (multi-user) through one thin layer. The test suite runs against both.

## Architecture

```text
 iPhone (home-screen web app)
   │  HTTPS over Tailscale
   ▼
 Next.js 16 (React 19, TypeScript) ── /api, /photos ──▶ FastAPI (Python 3.15)
   upload queue in IndexedDB                              │
                                                          ├─ OpenCV: find records in group photos
                                                          ├─ zxing: barcodes
                                                          ├─ Claude Haiku: read covers + labels (once)
                                                          ├─ match / levels / questions (local)
                                                          │
                                       ┌──────────────────┴──────────────────┐
                              Discogs catalogue (SQLite,             Your collection
                              read-only, rebuilt monthly)            (Postgres or SQLite) + photos
```

| Layer   | Tech                                                                                             |
| ------- | ------------------------------------------------------------------------------------------------ |
| Web     | Next.js 16 (App Router), React 19, TypeScript 7, plain CSS with light/dark tokens, Playwright    |
| API     | FastAPI, Python 3.15 (uv), background identify jobs on a thread pool that resume after a restart |
| Vision  | OpenCV, zxing-cpp, Pillow; Anthropic API (Claude Haiku) with structured output                   |
| Data    | SQLite + FTS5 (Discogs catalogue); Postgres or SQLite (collection), with the same SQL for both   |
| Hosting | An old Linux laptop: systemd, Postgres in Docker, Tailscale, nightly backups (restore tested)    |

## How it's built

- **Tests:** ~240 pytest tests on real dump samples and hand-written edge cases (double
  LPs, sub-tracks, mixed formats), run on SQLite and on Postgres (`make test-pg`), plus a
  Playwright smoke test. `make test` also type-checks the web app.
- **Checks:** ruff, mypy and prettier, run on every edited file by a hook.
- **Decisions are written down:**
  - [docs/decisions.md](docs/decisions.md) is a dated log of what was decided, what was
    tried and removed, and why.
  - [docs/review-2026-11-20.md](docs/review-2026-11-20.md) is a code and plan review.
  - The `docs/plan-*.md` and `docs/research-*.md` files are the design notes behind the
    bigger features.

## Running it

```bash
make install     # Python (uv) + web (npm) dependencies
make sample      # a quick partial Discogs build -> data/db/sample.sqlite
make dev         # UI http://localhost:5173 (hot reload) + API :8000
```

Point the app at the sample with `DEADWAX_DISCOGS=data/db/sample.sqlite` in `.env`.
Without `ANTHROPIC_API_KEY` it runs barcode-only. `make help` lists everything.

- **The full catalogue:**
  - `make download` fetches the latest monthly dump, checking its sha256.
    data.discogs.com rate-limits hard, so downloads are one at a time and honour
    `Retry-After`.
  - `make build` builds the database; this takes over an hour.
  - `make thin` makes the 13 GB serving copy.
  - `make update` downloads and builds each month.
- **Production:** `make start` / `make stop` serve the built app on :8000, with the API
  behind it on 127.0.0.1:8001.
- **Self-hosting:** [docs/deploy-laptop.md](docs/deploy-laptop.md) covers a headless
  Ubuntu Server laptop reached through Tailscale: systemd units, nightly backups,
  `make push-to-server` to copy the data across, and `make share`. `make share` publishes
  a read-only static page of the collection through Tailscale Funnel, with no prices,
  grades or full-size photos.

### Discogs schema highlights ([schema.py](src/deadwax/discogs/schema.py))

Everything in the dump is kept. The parts matching uses:

| Table                      | Use                                                                                         |
| -------------------------- | ------------------------------------------------------------------------------------------- |
| `releases`                 | title, country, year, master, `is_vinyl`, disc count, format summary                        |
| `release_labels.catno_key` | normalised catalogue number (`SHVL-804` → `SHVL804`)                                        |
| `release_identifiers`      | barcodes (UPC/EAN agree once leading zeros are dropped) and per-side matrix/runout strings  |
| `release_companies`        | Pressed By / Mastered At / Lacquer Cut At: who made a pressing                              |
| `release_tracks`           | positions (A1…D4): which disc and side a label photo is                                     |
| `runout_marks`             | runout signatures learned from the credits: engineers, mastering houses, plants, with years |
| `release_fts`              | FTS5 over titles, artists, labels, catalogue numbers and tracks, accent-insensitive         |

Release data comes from the [Discogs data dumps](https://data.discogs.com/) (CC0). Artist
sort names come from the MusicBrainz artist dump, at build time only.
