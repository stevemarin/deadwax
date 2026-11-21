# CLAUDE.md

Personal vinyl-collection app: photograph a record (front, back, labels, runouts),
identify the exact Discogs release, keep it in your collection. Mobile-first web
app used from an iPhone (no native iOS app — there's no Mac/Xcode in the loop).

## Layout

```text
src/vinyl/discogs/    Discogs monthly dump -> SQLite (download, parse, build, CLI `vinyl-data`)
src/vinyl/api/        FastAPI app: collection store, photo handling, Discogs queries
src/vinyl/identify/   photo -> release: barcodes (zxing) -> Claude extraction -> match/score
                      -> Claude comparison of close candidates (one question at a time)
web/                  Vite + React + TypeScript front-end (PWA-ish, iPhone home screen)
tests/                pytest; fixtures are real dump samples + hand-written releases/masters
data/                 gitignored: dumps/, db/, collection.sqlite, photos/, run/ (job pids/logs)
```

## Commands

Use the Makefile (`make help` lists everything):

- `make test` — pytest + web typecheck. Run before calling work done.
- `make fmt` / `make check` — ruff format + prettier / format check + mypy + tsc.
  A Claude Code hook (`.claude/hooks/check.sh`) formats each edited file and type-checks
  it (mypy for .py, tsc for web .ts/.tsx); fix what it reports. mypy still has known
  errors in older modules (match.py, images.py, barcodes.py, ...), so `make check` fails
  until those are cleaned up.
- `make dev` — API :8000 with reload + Vite :5173 with hot reload (proxies /api, /photos).
- `make start` / `make stop` — background production server (builds web/dist, serves on :8000).
  `make start JOB=update` runs a data refresh alongside; `make status`, `make logs JOB=...`.
- `make download` / `make build` / `make update` / `make sample LIMIT=...` — Discogs data.

## Decisions (don't undo without asking)

- **Data source is the full Discogs XML dump** (CC0), not the Discogs API — the user has
  other plans for the data. Keep *everything* in the DB, not just vinyl/matching fields.
- **No live Discogs data.** Marketplace prices and community ratings exist only in the
  Discogs API, and the user doesn't want them; don't add API lookups or price fields.
  The user's own metadata per item is their rating and the match certainty
  (`identify/certainty.py`, set when a release is chosen, editable).
- **Two databases.** `data/db/discogs_YYYYMMDD.sqlite` (rebuilt monthly, `current.sqlite`
  symlink, read-only to the app) and `data/collection.sqlite` (the user's records — never
  touched by rebuilds). Keep them separate.
- **Dumps contain no images.** Matching is identifier-based: catalog number, label,
  artist/title, tracks, disc count, mono/stereo, runout/matrix strings, and pressing
  details (label design, addresses, rights society) matched against Discogs release
  notes/identifiers/companies. Barcodes help only for ~1980+ records — most of the
  user's collection predates them, so never treat the barcode path as primary.
- **Runouts decide pressings.** Pressings of one album usually share catno and most of
  the matrix; `identify/match.py` scores runouts mainly on tokens that *differ between
  candidates* (lacquer suffix, STERLING/MASTERDISK, plant marks, symbols).
- **Two-pass scoring.** Pass 1 scores basics (catno, label, title, mono/stereo) to find
  the contenders (within 15 pts of the best); "what differs" for runouts and pressing
  details is computed within that group only. Computing it over all ~200 retrieved
  records made nearly every word look distinctive (real-data bug: "deep groove" scored
  for every Kind of Blue pressing). Real albums tie heavily on basics (Abbey Road
  PCS 7088: 30+ UK pressings at the same score) — that's expected; the comparison step
  gets up to 20 contenders, ties sorted earliest-year first.
- **Comparison step** (`identify/compare.py`): when the matcher's verdict is
  pressing/ambiguous/weak, Claude (effort `high`) gets the photos plus each close
  candidate's full Discogs entry and either picks one with the deciding detail or asks
  ONE question whose options map to candidate ids. Answering narrows locally with no
  API call; only "can't tell" (or several ids left) re-runs Claude. Model-returned ids
  are always filtered to the candidate list (`_sanitize`).
- **Claude models**: the user chose to start with `claude-haiku-5-5` for both extraction
  and comparison (`VINYL_EXTRACT_MODEL`, `VINYL_COMPARE_MODEL`) and evaluate it; Opus
  5.5 is the step up if Haiku struggles. One request per record with all photos labeled
  by role, structured output via `output_config.format` (strict JSON schema). Server-side
  refusal fallbacks are sent only for non-Haiku models (`extract.fallback_params`) —
  Haiku has none and rejects a fallback list. Without `ANTHROPIC_API_KEY` the app runs
  barcode-only. Model choice is the user's call; don't change it on your own.
- **Photos**: stored full-res (needed for crops/extraction) + thumbnail, EXIF-rotated,
  re-encoded **without metadata** (no GPS). Auto-cropping (cover squares, label circles)
  is planned and should be tuned on the user's real photos.

## Gotchas

- **data.discogs.com rate-limits hard** (HTTP 429, `Retry-After` ≈ 1 h) and ignores Range
  requests. Never fire parallel or exploratory requests at it; one sequential download at
  a time. For samples, cut from files already in `data/dumps/`.
- Cloudflare there 403s Python's default urllib user agent; the downloader uses httpx
  with its own UA.
- Dump records are one per line; split on `</tag>\n` (label records contain nested
  `<label>` sublabels, so `</label>` alone is not a boundary). Some single records are
  many MB — keep chunk scanning linear (`parse.iter_chunks`).
- The releases build takes ~1 h+ plus indexes/FTS; test parser changes with
  `make sample` or the fixtures, not full builds.
- FastAPI request models must be module-level (`from __future__ import annotations`
  breaks models defined inside `create_app`).
- `/add` and `/items/:id/capture` are different routes rendering the same page; don't
  navigate between them mid-upload (it remounts and drops upload state).
- Environment is WSL2: the phone can't reach it directly — Tailscale (`tailscale serve`)
  or WSL mirrored networking. See README.
- Python is 3.15 via uv; web uses Node 26, TypeScript 7, Vite 8, React 19.

## Conventions

- Python: ruff format (line length 100), mypy-clean type hints, small modules, docstrings that explain *why*. Tests next to the
  behaviour they pin (normalization, chunking, build contents, API, matching).
- Normalize identifiers only through `vinyl/discogs/normalize.py` so build-time keys
  and query-time keys always agree.
- Front-end: prettier (print width 100); plain CSS with tokens in `web/src/styles.css` (light + dark), no UI kit;
  inputs ≥16px (iOS zoom), safe-area insets, 44px touch targets.
