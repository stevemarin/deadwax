# CLAUDE.md

Personal vinyl-collection app: photograph a record (front, back, labels, runouts),
identify the exact Discogs release, keep it in your collection. Mobile-first web
app used from an iPhone. Heading toward a sold product: web-first multi-user, then a
Capacitor iOS app built on a Mac — see `docs/ROADMAP.md`. Until that phase there's no
Mac/Xcode in the loop, so keep everything platform-neutral.

## Layout

```text
src/vinyl/discogs/    Discogs monthly dump -> SQLite (download, parse, build, CLI `vinyl-data`)
src/vinyl/api/        FastAPI app: collection store, photo handling, Discogs queries,
                      background identify jobs, PDF collection report (report.py)
src/vinyl/identify/   photo -> release: barcodes (zxing) -> Claude extraction -> match/score
                      -> Claude comparison of close candidates (one question at a time)
web/                  Vite + React + TypeScript front-end (PWA-ish, iPhone home screen);
                      batch-scan queue in web/src/queue.ts (IndexedDB)
tests/                pytest; fixtures are real dump samples + hand-written releases/masters
data/                 gitignored: dumps/, db/, collection.sqlite, photos/, run/ (job pids/logs)
```

## Commands

Use the Makefile (`make help` lists everything):

- `make test` — pytest + web typecheck. Run before calling work done. `make test-pg`
  runs the Python suite on Postgres too (`make pg-up` first): do that for any change
  to SQL in `store.py` / `accounts.py`.
- `make fmt` / `make check` — ruff format + prettier / format check + mypy + tsc.
  A Claude Code hook (`.claude/hooks/check.sh`) formats each edited file and type-checks
  it (mypy for .py, tsc for web .ts/.tsx); fix what it reports. mypy still has known
  errors in older modules (match.py, images.py, barcodes.py, ...), so `make check` fails
  until those are cleaned up.
- `make dev` — API :8000 with reload + Vite :5173 with hot reload (proxies /api, /photos).
- `make start` / `make stop` — background production server (builds web/dist, serves on :8000).
  `make start JOB=update` runs a data refresh alongside; `make status`, `make logs JOB=...`.
- `make download` / `make build` / `make update` / `make sample LIMIT=...` — Discogs data.
- `make thin` — serving copy of the Discogs DB for deployment (`discogs/thin.py`): vinyl
  releases and only the tables the app reads → `data/db/serving.sqlite`. Point the app at
  it with `VINYL_DISCOGS`. The full DB stays the source of truth (other uses); a feature
  that needs a dropped table adds it to `thin.KEEP`.

## Decisions (don't undo without asking)

- **Data source is the full Discogs XML dump** (CC0), not the Discogs API — the user has
  other plans for the data. Keep *everything* in the DB, not just vinyl/matching fields.
- **No live Discogs data.** Marketplace prices and community ratings exist only in the
  Discogs API, and the user doesn't want them; don't add API lookups or market-price fields.
  The one exception (planned): Discogs OAuth to import a user's own collection/wantlist
  release ids — everything else about those releases still resolves from the dump, and
  matching never calls the API. Values are user-entered only (purchase price/value), never
  fetched. The user's own metadata per item is their rating and the match certainty
  (`identify/certainty.py`, set when a release is chosen, editable).
- **Two databases.** `data/db/discogs_YYYYMMDD.sqlite` (rebuilt monthly, `current.sqlite`
  symlink, read-only to the app) and the collection — Postgres when `VINYL_DATABASE_URL`
  is set, else `data/collection.sqlite` (the user's records — never touched by rebuilds).
  Keep them separate. Collection SQL goes through `api/db.py` and must run on both:
  `?` placeholders, `{FLOAT}`/`{SERIAL_PK}` in DDL, `ON CONFLICT DO NOTHING` (not
  `INSERT OR IGNORE`; after `INSERT … SELECT` add `WHERE true`), no SQLite-only features
  (search is Python, see `store.search`). `make pg-migrate` copies SQLite → Postgres.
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
  PCS 7088: 30+ UK pressings at the same score) — that's expected; questions narrow
  them, ties sorted earliest-year first.
- **Claude reads photos once; matching never calls it** (decided 2026-11-20). The model
  only runs in the photo phase: box detection on the fronts photo, then ONE request
  reading every new record's front + back cut-outs (`extract.extract_many`, ≤10 records
  per request, cost shared across them in `api_calls`). The reading is stored on the
  item (`identify.extraction`, `_read.photo_ids`). `service.identify` is local: barcodes
  + stored reading + typed runouts → match → groups → questions. Claude reads again only
  for `?read=true`: a label photo added because the covers had no text
  (`covers.status == "needs_label"`; the queue decides with `read: "auto"`), or "read
  them" on the record page for unread photos. `cover_guess` (recognised artwork on a
  textless cover) is shown as a guess, never matched on.
- **Questions come from the Discogs data, not the model** (`identify/pressings.py`;
  the old Claude comparison step was removed — its questions were often about missing
  data or details nobody could check). `groups` folds entries with the same catalog
  number + runouts and says what differs (real data: 14 Abbey Road PCS 7088 entries list
  only "YEX 749/750" and differ by country — incomplete, not duplicates; never delete
  them). `next_question` picks the visible attribute that splits the contenders best:
  label colour (parsed from notes), label name, country, the matrix-with-suffix per
  side, stamps/symbols, visible format words. Entries that don't record an attribute
  stay in every option. Answers narrow locally (`/answer`), "can't tell" moves on.
- **Claude models**: the user chose to start with `claude-haiku-5-5` for reading
  (`VINYL_EXTRACT_MODEL`, `VINYL_DETECT_MODEL`) and evaluate it; Opus 5.5 is the step up
  if Haiku struggles. Photos labeled by role (and record, in a batch), structured output
  via `output_config.format` (strict JSON schema). Server-side
  refusal fallbacks are sent only for non-Haiku models (`extract.fallback_params`) —
  Haiku has none and rejects a fallback list. Without `ANTHROPIC_API_KEY` the app runs
  barcode-only. Model choice is the user's call; don't change it on your own.
- **Photos**: stored full-res (needed for crops/extraction) + thumbnail, EXIF-rotated,
  re-encoded **without metadata** (no GPS). One photo per role except
  `gatefold`/`inner`/`insert`/`other`;
  runouts are per side (`runout_a`..`runout_f`, like `label_a`..`label_f`).
- **Crops** sit next to the original (`<id>_crop.jpg`, thumbnail from the crop), never
  replace it, and **Claude always reads originals** so a bad crop can't hide a detail.
  Extraction suggests crops (covers, labels) in the same call; a user crop (or "whole
  photo") is `crop_locked` and suggestions never touch it. Box editing is by hand on
  the phone — tune suggestions on real photos.
- **Group photos** (several records in one shot): one Claude detection call
  (`identify/detect.py`, logged as stage `detect`, not counted per record) suggests a box
  per sleeve/label; the user fixes boxes; each box becomes a quick-mode draft whose
  cut-out is its front (or label_a) photo. The backs photo (records flipped in place)
  reuses the boxes: `back_group`/`back_boxes` → `back` (or `label_b`). Group originals
  stay in `photos/_groups/`.

- **Capture modes**: quick (center label + runout, optional back) and full. Batch scan
  is quick mode; records queue in IndexedDB and the server identifies them in the
  background (`?background=true`, thread pool, `identify_state` on the item; runs left
  queued/running resume on restart).
- **Every Claude call is logged** in `api_calls` (tokens + USD from `identify/costs.py`,
  kept even when items are deleted). Settings → Scan costs shows per-record median/p95 by
  mode; scan-plan prices come from these numbers. Update `costs.PRICES` when prices change.
- **Your values are yours**: purchase price/date, value, Goldmine grades — typed by the
  user, one currency per collection (settings table). The report says "documentation
  report", never "certified"/"appraisal".

- **Accounts** (Phase 1): passwordless email sign-in — one email with a link *and* a
  6-digit code (an iPhone home-screen app has its own cookies, so the link signs in
  Safari, not the app; the code works in the app). `api/accounts.py`, tables in the
  collection DB; only hashes of tokens/codes/session ids stored. `VINYL_AUTH=off`
  (default) = single-user: every request is the owner (`VINYL_OWNER_EMAIL`); records
  from before accounts are adopted by the owner on start. Email goes to the server log
  until a provider is chosen (`api/mail.py`). Sign in with Apple comes in Phase 2.
- **Every route takes `user: CurrentUser`** and checks ownership (`item_or_404`,
  `photo_or_404`, `group_meta`): someone else's record is a 404. Collection-wide store
  queries take `user_id`. Photo files are served by an owner-checked route, not a
  static mount.

- **AI consent**: nothing goes to Anthropic without `users.ai_consent_at`
  (`require_ai_consent` in app.py: identify, "can't tell" re-runs, group detection,
  background jobs re-check). 403 `{code: "ai_consent_required"}` → the UI shows
  `AiConsent`. Barcode-only reading needs no consent. Any new Claude call must check it.
- **Privacy promises are code**: `web/src/pages/Privacy.tsx` describes retention and
  deletion as implemented (tombstones keep only id/owner/timestamps; account deletion
  is a hard delete, the api_calls log is kept as user 'deleted'; expired sign-ins and
  sessions are purged). Change one, change the other.

- **Discogs import** (`api/discogs_account.py`): OAuth 1.0a (HMAC via oauthlib), read
  only: `/oauth/identity`, collection folder 0, wants. Tokens Fernet-encrypted
  (`VINYL_SECRET_KEY` or `data/secret.key`). Imported records: `source='discogs'`,
  `verified_at` NULL until photos + identification pick a release (`audit_result`
  confirmed/corrected). Re-imports skip known `discogs_instance_id`s — kept on tombstones
  so a deleted record never comes back. Releases newer than the dump fall back to
  Discogs' `basic_information`. Endpoint shapes come from python3-discogs-client
  (discogs.com refuses automated reads of its docs); tests fake the API with
  `httpx.MockTransport`.

- **Runouts are typed, not photographed** (decided 2026-11-20; runout photos tabled):
  dead wax rarely photographs well enough to read. `items.runouts_json` ([{side, text}]),
  entered with a symbol/stamp palette (`RunoutEntry`); they join `Evidence.runouts` as
  (side, text). **Assume they're noisy** (`identify/runouts.py`): look-alike characters
  fold (`normalize.runout_fuzzy`), one edit per token tolerated (not on 1–2 char suffixes:
  '-1' vs '-2' is a different pressing), order ignored, sides scored separately, and an
  entry that records only the base matrix keeps partial credit instead of tying with a
  contradicting one. Retrieval tries the longest matrix prefix first, then look-alike /
  transposed variants. While typing, `/runout-suggestions` offers the album's known
  runouts (master's pressings, narrowed by catno). Old runout photos still display.
- **One way to add records** (`/add`, pages/Scan.tsx): fronts photo (one or many) →
  boxes (Claude, or layout presets/drawing) → backs photo, same boxes → records created
  and read in one request (background) → per record: label (asked for when the covers
  weren't enough), other sides, inner sleeve / gatefold / fold-out, typed runouts with
  suggestions → queue uploads → local identify. `/items/:id/capture` only edits a
  record's photos. The record page's search takes a pasted Discogs release link too.
- Identification results carry a **funnel** (`match.funnel`): pressings of the album,
  how many share the catalog number, how many are still close, and which evidence
  narrowed it — shown as "Showing best X of N pressings …".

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
- **Collection deletes are soft** (`deleted_at` on `items` and `photos`, kept as tombstones
  for future sync — see `docs/ROADMAP.md` "Storage model"). Every query in `store.py` must
  filter `deleted_at IS NULL`; never hard-`DELETE` collection rows.
- `/add` and `/items/:id/capture` are different routes rendering the same page; don't
  navigate between them mid-upload (it remounts and drops upload state).
- Environment is WSL2: the phone can't reach it directly — Tailscale (`tailscale serve`)
  or WSL mirrored networking. See README.
- Python is 3.15 via uv; web uses Node 26, TypeScript 7, Vite 8, React 19.
- Dev Postgres (Docker) listens on **127.0.0.1:55432**, not 5432: with WSL mirrored
  networking, 5432 is already taken by another Postgres on this machine.
- Tests must never see the app's settings: `make` exports `.env` (VINYL_AUTH,
  VINYL_DATABASE_URL, …) and `tests/conftest.py` clears them (`APP_ENV`). Add any new
  VINYL_* setting there.

## Conventions

- Python: ruff format (line length 100), mypy-clean type hints, small modules, docstrings that explain *why*. Tests next to the
  behaviour they pin (normalization, chunking, build contents, API, matching).
- Normalize identifiers only through `vinyl/discogs/normalize.py` so build-time keys
  and query-time keys always agree.
- Front-end: prettier (print width 100); plain CSS with tokens in `web/src/styles.css` (light + dark), no UI kit;
  inputs ≥16px (iOS zoom), safe-area insets, 44px touch targets.
