# CLAUDE.md

Deadwax (formerly Crate; package `deadwax`, settings `DEADWAX_*`), a personal vinyl-collection app: photograph a record (covers, labels), type its runouts,
identify the exact Discogs release, keep it in your collection. Mobile-first web app used
from an iPhone. Heading toward a sold product: web-first multi-user, then a Capacitor iOS
app built on a Mac — see `docs/ROADMAP.md`. Until that phase there's no Mac/Xcode in the
loop, so keep everything platform-neutral.

Why things are the way they are (dated decisions, real-data findings, what was tried and
removed): `docs/decisions.md`. Open review findings: `docs/review-2026-11-20.md`.

## Layout

```text
src/deadwax/discogs/    Discogs monthly dump -> SQLite (download, parse, build, CLI `deadwax-data`);
                      artist sort names with MusicBrainz's artist dump (musicbrainz.py)
src/deadwax/api/        FastAPI app: collection store, photo handling, Discogs queries,
                      background identify jobs, PDF collection report (report.py)
src/deadwax/identify/   photos -> release: records found in group photos locally (segment,
                      OpenCV; detect = Claude fallback); Claude reads covers once (extract);
                      barcodes (zxing) + reading + typed runouts -> match/score (local)
                      -> pressing groups and questions from the Discogs data (pressings.py)
deploy/               self-hosting: backup.sh (collection DB, photos, keys -> BACKUP_DEST),
                      push-to-server.sh (serving DB + collection from the PC to the server),
                      the share page's timer (api/share.py)
                      systemd unit templates (docs/deploy-laptop.md)
web/                  Next.js (App Router) + React + TypeScript front-end (PWA-ish, iPhone
                      home screen): routes in web/src/app/ are thin wrappers around client
                      screens in web/src/views/ (not src/pages/: Next would read that as its
                      Pages Router); batch-scan queue in web/src/queue.ts (IndexedDB);
                      Playwright browser tests in web/e2e/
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
  until those are cleaned up. Prettier reformats Markdown: never start a wrapped line
  with `+` or `-` (it becomes a list item).
- `make dev` — API :8000 with reload + Next.js :5173 with hot reload (rewrites /api, /photos
  to the API: `web/next.config.ts`, `DEADWAX_API_URL`).
- `make start` / `make stop` — background production server: Next.js standalone on :8000,
  FastAPI behind it on 127.0.0.1:8001 (`API_PORT`). The API address is fixed at build time.
- `make web-e2e` — Playwright browser tests against a running app (`make dev` first).
  `make start JOB=update` runs a data refresh alongside; `make status`, `make logs JOB=...`.
- `make download` / `make build` / `make update` / `make sample LIMIT=...` — Discogs data.
- `make install-service` / `make backup` — self-hosting on a spare Linux machine
  (`docs/deploy-laptop.md`): systemd units for the app and a nightly backup of what
  can't be rebuilt (collection DB, photos, `secret.key`, `.env`) to `BACKUP_DEST`.
- `make share` / `make share-off` — a read-only static page of the owner's collection
  (`api/share.py`, `deadwax-share`) in `data/share/<token>/`, for `tailscale funnel`;
  rebuilt hourly by `deadwax-share.timer`. Public fields and one cover thumbnail only:
  never values, grades, notes, runouts, other photos or originals.
- `make thin` — serving copy of the Discogs DB for deployment (`discogs/thin.py`): vinyl
  releases and only the tables the app reads → `data/db/serving.sqlite`. Point the app at
  it with `DEADWAX_DISCOGS`. The full DB stays the source of truth; a feature that needs a
  dropped table adds it to `thin.KEEP`. Of the credits it keeps only cutting/mastering
  ones (`release_extraartists`), for runout signatures; it keeps `release_artists` and
  their `artist_sort`, and the `masters` of vinyl releases (album-level records).
- `make musicbrainz` — artist sort names into `current.sqlite` (`discogs/musicbrainz.py`):
  downloads the latest MusicBrainz artist dump to `data/musicbrainz/` (~1.7 GB) unless
  it's there, writes `mb_artists` and `artist_sort`. `build` does it too from a dump
  already downloaded (Discogs rules alone without one); `thin` copies the sort names.
- `make signatures` — (re)learn runout signatures into `current.sqlite` without a rebuild
  (`discogs/signatures.py`; `build` does it too, `thin` copies them): `runout_marks`
  (engineers, mastering houses, plants, with era and genres) and `runout_mark_tokens`
  (their runout tokens and as-written credit names).

## Rules (don't undo without asking — reasons in docs/decisions.md)

### Data

- **Source is the full Discogs XML dump** (CC0), not the Discogs API. Keep _everything_
  in the DB, not just vinyl/matching fields.
- **No live Discogs data**: no API lookups, marketplace prices or community ratings. The
  one exception is the OAuth import of a user's own collection/wantlist release ids;
  everything else resolves from the dump, and matching never calls the API. Values
  (purchase price/value) are user-entered only. The user's own per-item metadata is their
  rating and the match certainty (`identify/certainty.py`, set when a release is chosen,
  editable).
- **MusicBrainz is build-time only**: its artist dump (CC0 core data) gives sort names
  and person/group (`artist_sort`; the app reads it via `DiscogsDB.artist_sorts`). Its
  split goes on the Discogs spelling; a band named after a real person in it files as
  that person ("Cooper, Alice"; Jethro Tull stays). Never call the MusicBrainz API, and
  don't take its tags, genres or ratings.
- **Two databases, kept separate.** Discogs: `data/db/discogs_YYYYMMDD.sqlite`
  (`current.sqlite` symlink, read-only to the app). Collection: Postgres when
  `DEADWAX_DATABASE_URL` is set, else `data/collection.sqlite` (never touched by rebuilds).
- **Collection SQL runs on SQLite and Postgres**, through `api/db.py`: `?` placeholders,
  `{FLOAT}`/`{SERIAL_PK}` in DDL, `ON CONFLICT DO NOTHING` (not `INSERT OR IGNORE`; after
  `INSERT … SELECT` add `WHERE true`), no SQLite-only features (search is Python, see
  `store.search`). `make pg-migrate` copies SQLite → Postgres.

### Matching (`identify/`)

- **Identifier-based** (dumps have no images): catalog number, label, artist/title,
  tracks, disc count, mono/stereo, runout/matrix strings, and pressing details (label
  design, addresses, rights society) against Discogs notes/identifiers/companies.
  Barcodes help only ~1980+ — never treat the barcode path as primary.
- **Runouts decide pressings**: `match.py` scores them mainly on tokens that _differ
  between candidates_ (lacquer suffix, STERLING/MASTERDISK, plant marks, symbols).
- **Two-pass scoring**: pass 1 scores basics (catno, label, title, mono/stereo) to find
  the contenders (within 15 pts of the best); "what differs" for runouts and pressing
  details is computed within that group only, never over all retrieved records. Heavy
  ties on basics are expected; questions narrow them. Ties currently sort earliest year
  first (under review).
- **Runouts are typed, not photographed**: `items.runouts_json` ([{side, text}]), entered
  with a symbol/stamp palette (`RunoutEntry`), joined to `Evidence.runouts` as (side,
  text). **Assume they're noisy** (`runouts.py`): look-alikes fold
  (`normalize.runout_fuzzy`; 1–2 char codes fold only O/0 and I/L/1), one edit per token
  tolerated but not on 1–2 char suffixes ('-1' vs '-2' is a different pressing) nor on a
  code letter inside a token ('5129A' vs '5129B'); different matrix prefixes (XEX/YEX
  mono/stereo, AL/BL sides) are different matrices; order ignored, sides scored
  separately, an entry with only the base matrix keeps partial credit. Retrieval tries
  the longest matrix prefix first, then look-alike / transposed variants.
  `/runout-suggestions` offers the album's known runouts while typing. Old runout photos
  still display. `runouts.roles` labels tokens (matrix, suffix, engineer, studio, plant,
  …) using `marks.lookup` (the build's signature tables).
- **Typed marks count through credits** (`marks.credit_points`, ±12, below runouts' 30):
  a mark (RL, T1, STERLING) a candidate's runouts don't show gains when its credits name
  that engineer/studio/plant, loses when a _decisive_ credit (Pressed By, Lacquer Cut
  At/By, Mastered At/By) names another, and loses a little outside the mark's years.
  Only firm marks count against (unambiguous, ≥25% share, ≥200 releases, not a single
  letter); numbers and suffix-shaped codes are never marks. Questions can ask whose
  plant/studio/engineer mark is in the runout (`mark:<role>`, from decisive credits).
- **Questions come from the Discogs data, never the model** (`pressings.py`), and are
  asked only when refining a record (the record page), never while adding. `groups`
  folds entries with the same catno + runouts and says what differs — they're incomplete
  entries, not duplicates: never delete them. `next_question` picks the visible attribute
  that best splits the contenders, **runout questions first** (`matrix:`, `mark:`,
  `stamp:`: pick what's etched instead of typing it), with "none of these" and a hint;
  entries that don't record an attribute stay in every option. At most
  `MAX_QUESTIONS` (3). `/answer` narrows locally; "can't tell" moves on; `{undo: true}`
  takes the last answer back. A picked matrix runout is saved on the item like a typed
  one.
- Results carry a **funnel** (`match.funnel`): "Showing best X of N pressings …".
- **Three levels** (`levels.py`, docs/plan-covers-first-2026-11-22.md): the contenders
  say how far identification got: **album** (shared master; no master = the release, unless a contending master has the same artist and title: then it joins that album),
  **edition** (also same label + catno + country), **pressing** (one release, or entries
  with the same catno and the same recorded runouts). A printed country filters the
  contenders when any match (the matcher's 3 points never split editions). Without one,
  the owner's **preferred countries** (Settings, `user_settings.countries`, in order) are
  assumed within one album only, and the note says "Assumed US, your preferred country";
  changing them re-levels the photo-placed records locally (`relevel`, no Claude). Short of a
  pressing, a plain-words `note` says what's left and what differs
  (`pressings.differences`). Stored as `identify.level` and **applied to the record after
  every identification** (`api/record_level.py`): `items.level`, `level_note`,
  `edition_json`; `level_by` is `photos` (recomputed each run), `you` (picked a release)
  or `discogs` (imported), and only `photos` levels change. `release_id` is set **only
  for a pressing**; an album/edition record shows `album_release_id` (the master's main
  release if vinyl, else the best contender) with the master's original year, and an
  album has no label/catno. Unmatched records are left alone. The UI shows the level
  (collection filters and badges; the record page's level panel): an album/edition
  record shows only what its pressings share and offers **Refine** (questions,
  candidates, search, typed runouts, dead-wax photos beside runout questions) and **"Not
  in Discogs: keep it"** (`keep_level`: `level_by` → `you`; `false` hands it back to
  identification). The report states each record's level.

### Claude

- **Claude reads photos once; matching never calls it.** Records in group photos are found
  locally (`segment.py`, OpenCV; Claude `detect` only when that isn't sure), then ONE
  request, after the batch's last record (`POST /api/items/read`), reads every record's
  front, back and label cut-outs, labels added per record included
  (`extract.extract_many`, ≤10 records per request, cost shared in `api_calls`). Requests
  stream (`extract.ask`): the SDK refuses big non-streaming ones before sending. The
  reading is stored on the item (`identify.extraction`, `_read.photo_ids`).
  `service.identify` is local (barcodes, the stored reading and typed runouts go to
  match, groups, questions). Claude reads again only for `?read=true`: a label photo added
  because `covers.status == "needs_label"` (the queue decides with `read: "auto"`), or
  "read them" on the record page. `cover_guess` is shown as a guess, never matched on.
- **Models are the user's call** — don't change them. Reading uses `claude-haiku-5-5`
  (`DEADWAX_EXTRACT_MODEL`, `DEADWAX_DETECT_MODEL`); Opus 5.5 is the step up. Photos labeled
  by role (and record, in a batch); structured output via `output_config.format` (strict
  JSON schema). Refusal fallbacks only for non-Haiku models (`extract.fallback_params`):
  Haiku rejects a fallback list. Without `ANTHROPIC_API_KEY` the app runs barcode-only.
- **Every Claude call is logged** in `api_calls` (tokens + USD from `identify/costs.py`,
  kept even when items are deleted); Settings → Scan costs shows median/p95 per record.
  Update `costs.PRICES` when prices change.
- **AI consent**: nothing goes to Anthropic without `users.ai_consent_at`
  (`require_ai_consent` in app.py; background jobs re-check). 403
  `{code: "ai_consent_required"}` → the UI shows `AiConsent`. Barcode-only needs no
  consent. Any new Claude call must check it.

### Photos and adding records

- **Photos**: full-res + thumbnail, EXIF-rotated, re-encoded **without metadata** (no
  GPS). One photo per role except `gatefold`/`inner`/`insert`/`other` and dead wax
  `runout_a`..`runout_f` (several per side); labels are `label_a`..`label_f`.
- **Only covers and labels are read** (`service.READ_ROLES`): dead wax, inner sleeves,
  inserts and posters are stored for refining and never sent to Claude in reading (the
  privacy page says so). Crop suggestions are numbered over the read photos only
  (`readable`).
- **Dead wax is straightened, then checked, not read** (`identify/deadwax.py`): the ring
  around the label (found by its edge; photos taken label-centred, whole ring in frame)
  unwrapped into 4 rows, plus a copy with the light evened out (glare filled tightly:
  people hold the light right by the etching). Served by `GET /api/photos/{id}/strip`,
  cached as `<id>_strip.jpg` / `_stripc.jpg`; shown on the record page (`DeadWax.tsx`).
  Only when you tap "Check against Discogs runouts" (consent) does Claude get the strips,
  as-is and turned over, with the contenders' Discogs runouts numbered
  (`identify/runout_check.py`, stage `runout`, `DEADWAX_RUNOUT_MODEL`): it transcribes
  first, then names only candidates its reading supports. Stored as
  `identify.runout_check`; "Use this runout" saves it like a typed one; a release that
  fits every side can be chosen.
- **Crops** sit next to the original (`<id>_crop.jpg`, thumbnail from the crop), never
  replace it; **Claude always reads originals**. Extraction suggests crops; a user crop
  (or "whole photo") is `crop_locked` and suggestions never touch it.
- **Group photos**: boxes are found on the server (`identify/segment.py`: discs by
  darkness + Hough circles, label = middle third; covers by floor colour/texture, touching
  covers cut along long straight edges). Only when its boxes aren't one size and roughly
  square does Claude find them (`identify/detect.py`, stage `detect`, needs consent; not
  counted per record). The user fixes boxes; each box becomes a
  quick-mode draft with its cut-out as `front` (or `label_a`). The backs photo reuses the
  boxes (`back_group`/`back_boxes` → `back` or `label_b`). Originals in `photos/_groups/`.
- **One way to add records** (`/add`, views/Scan.tsx), the same for 1 record or many:
  fronts photo → boxes → backs photo → optionally the discs laid out where the covers
  were: side A labels photo (detected, paired with records by position, `pairing.ts`)
  and side B (flipped in place, same boxes) → records created with all cut-outs
  (`read_later`: `identify_state` 'waiting') → per record: anything missing, and extras
  (dead wax, inner sleeves, inserts, posters; stored, not read) → queue uploads, the
  last record asks for one read of the batch (`readBatch`; a batch left waiting is read
  after `READ_LATER_S` anyway) → local identify →
  each record lands at its level (album / edition / pressing). **No questions, typed
  runouts or release picking in the add flow**: refining is on the record page. A hint
  from the measured label size says what small labels lose; there's no maximum. `/items/:id/capture` only edits a record's
  photos. The record page's search takes a pasted Discogs release link too.
- **Capture modes**: quick and full; batch scan is quick. Records queue in IndexedDB; the
  server identifies in the background (`?background=true`, thread pool, `identify_state`
  on the item; queued/running jobs resume on restart).
- **Your values are yours**: purchase price/date, value, Goldmine grades, one currency
  per collection. The report says "documentation report", never "certified"/"appraisal".

### Accounts, privacy, import

- **Accounts**: passwordless email — one email with a link _and_ a 6-digit code (the code
  is what works in the home-screen app). `api/accounts.py`; only hashes of tokens, codes
  and session ids are stored. `DEADWAX_AUTH=off` (default) = single-user: every request is
  the owner (`DEADWAX_OWNER_EMAIL`), who adopts pre-account records on start. Email goes to
  the server log until a provider is chosen (`api/mail.py`).
- **Every route takes `user: CurrentUser`** and checks ownership (`item_or_404`,
  `photo_or_404`, `group_meta`): someone else's record is a 404. Collection-wide store
  queries take `user_id`. Photo files go through an owner-checked route, not a static
  mount.
- **Privacy promises are code**: `web/src/views/Privacy.tsx` describes retention and
  deletion as implemented (tombstones keep only id/owner/timestamps; account deletion is
  a hard delete, `api_calls` kept as user 'deleted'; expired sign-ins and sessions
  purged). Change one, change the other.
- **Discogs import** (`api/discogs_account.py`): OAuth 1.0a (HMAC via oauthlib), read
  only: `/oauth/identity`, collection folder 0, wants. Tokens Fernet-encrypted
  (`DEADWAX_SECRET_KEY` or `data/secret.key`). Imported records: `source='discogs'`,
  `verified_at` NULL until identification picks a release (`audit_result`
  confirmed/corrected). Re-imports skip known `discogs_instance_id`s, kept on tombstones
  so a deleted record never comes back. Releases newer than the dump fall back to
  `basic_information`. Endpoint shapes come from python3-discogs-client; tests fake the
  API with `httpx.MockTransport`.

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
- Python is 3.15 via uv; web uses Node 26, TypeScript 7, Next.js 16, React 19.
- Dev Postgres (Docker) listens on **127.0.0.1:55432**, not 5432: with WSL mirrored
  networking, 5432 is already taken by another Postgres on this machine.
- Tests must never see the app's settings: `make` exports `.env` (DEADWAX_AUTH,
  DEADWAX_DATABASE_URL, …) and `tests/conftest.py` clears them (`APP_ENV`). Add any new
  DEADWAX_* setting there.

## Conventions

- Python: ruff format (line length 100), mypy-clean type hints, small modules, docstrings
  that explain _why_. Tests next to the behaviour they pin (normalization, chunking,
  build contents, API, matching).
- Normalize identifiers only through `vinyl/discogs/normalize.py` so build-time keys
  and query-time keys always agree.
- Front-end: prettier (print width 100); plain CSS with tokens in `web/src/styles.css`
  (light + dark), no UI kit; inputs ≥16px (iOS zoom), safe-area insets, 44px touch
  targets.
- When a decision changes, update the rule here and add a dated entry to
  `docs/decisions.md` saying what changed and why.
