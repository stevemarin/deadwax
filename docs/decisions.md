# Decisions and their history

Why the rules in `CLAUDE.md` exist: what was decided, when, and the real-data findings or
failed approaches behind each one. `CLAUDE.md` holds the current rules; this file holds the
reasons. When a decision changes, add a dated entry here rather than rewriting the old one.

## Name

- **Deadwax** (2026-11-23). The app was "Crate" to its user and "vinyl" in code; both are
  now Deadwax: package `deadwax`, CLI `deadwax-data`, settings `DEADWAX_*`, Postgres user
  and database `deadwax` (volume `deadwax-pg`; the data was copied from `crate-pg`, which
  is left until deleted by hand). Two internal names keep "crate": the phone's upload
  queue (`crate-queue` in IndexedDB; renaming would strand photos waiting to upload) and
  the old session cookie, still accepted so a phone signed in before the rename stays
  signed in.

## Data

- **Full Discogs XML dump, not the API.** The dump is CC0, so commercial use is fine, and
  the owner has other plans for the data beyond this app. That's why the DB keeps
  everything, not just vinyl/matching fields, and why `make thin` produces a separate
  serving copy instead of trimming the main build.
- **No live Discogs data.** Marketplace prices and community ratings exist only in the
  Discogs API. The owner doesn't want them in the product: no price feed, and "rarity" is
  worked out from the dump only (how many pressings exist, earliest pressing). Values are
  typed by the user.
- **OAuth import is the one exception** (2026-11-20). Reading a user's own collection and
  wantlist release ids is allowed so people can bring an existing Discogs catalogue in.
  Everything else about those releases resolves from the dump. Endpoint shapes come from
  python3-discogs-client because discogs.com refuses automated reads of its docs.
- **MusicBrainz artist dump for sort names** (2026-11-21). Discogs has no sort names and
  only a weak person/group signal, so "Cooper, Alice" vs "Steely Dan" can't come from it
  alone. MusicBrainz's artist JSON dump (CC0 core data; ~1.7 GB, about 3 minutes to
  read) links 79% of vinyl releases' artists to their Discogs id (95% of artists with ≥50
  vinyl releases, 99% with ≥200), with a curated sort name and type. Build time only:
  `make musicbrainz` writes `mb_artists` and `artist_sort` into the full DB, `thin` copies the
  sort names (and vinyl `release_artists`, which serving lacked), and the app never calls
  MusicBrainz. MusicBrainz's sort name gives the _split_ (where the surname is); it's
  applied to the Discogs spelling, because its own spellings aren't what's on the sleeve
  ("Chopin, Fryderyk", "Česká filharmonie"). Owner's rule: a band named after a person in
  it files as that person (the Alice Cooper band → "Cooper, Alice"; Jethro Tull stays);
  only when the member is known to be a real person (MusicBrainz Person or a Discogs real
  name), since one-person projects list themselves as their own member. Without a
  MusicBrainz link: members → group, real name or in a group → person, neither → as
  written. A simple "drop The, invert people" rule alone agreed with MusicBrainz on 76% of
  the top 3,000 artists. Not taken from MusicBrainz: tags/genres and ratings
  (supplementary data, different terms; ratings are ruled out anyway). Candidates for
  later: place/label dates (plant and studio eras for runout marks), release-group first
  release dates, romanized names. MetaBrainz asks commercial users to become supporters.
- **"How many people own it" weighting: not doing.** It would need the live API, and it
  would favour common pressings over the rare ones people most want identified.
- **Two databases.** The Discogs DB is rebuilt monthly and must never touch the user's
  records; the collection must survive every rebuild. Postgres was added for Phase 1
  (many users writing at once, managed backups, the future sync target); SQLite stays for
  single-user use and tests, so all collection SQL is written to run on both.

## Matching

- **Barcodes aren't primary.** They exist only on ~1980+ records, and most of the owner's
  collection predates them.
- **Runouts decide pressings.** Pressings of one album usually share the catalog number
  and most of the matrix, so the shared tokens say nothing about _which_ pressing it is.
  The lacquer suffix, mastering marks (STERLING, MASTERDISK), plant marks and symbols do.
- **Two-pass scoring** — real-data bug that caused it: computing "what differs" over all
  ~200 retrieved records (many unrelated) made nearly every word look distinctive;
  "deep groove" scored for every Kind of Blue pressing. Restricting it to the contenders
  (within 15 pts on basics) fixed that.
- **Heavy ties are expected.** Abbey Road PCS 7088 has 30+ UK pressings at the same score
  on basics. Questions narrow them. Ties sort earliest year first (see review: this
  biases toward the most valuable answer and is open for change).
- **Groups, not deduplication.** On real data, Abbey Road PCS 7088 has 108 vinyl entries;
  35 share their runouts with another entry, and 14 list only "YEX 749 / YEX 750" and
  differ by country (India, Korea, Israel, Peru…). They're entries without the lacquer
  suffix, not duplicates, so they're folded into groups and never deleted.

- **Records land at the level their photos support** (2026-11-22). Runouts were the
  hardest part of adding records (unreadable, unclear which differences matter, often no
  exact Discogs entry), so identification now keeps a record as album, edition or
  pressing without anyone picking a release (plan: docs/plan-covers-first-2026-11-22.md;
  simulated perfect cover readings reach album 97%, edition 80%, pressing 61%). Owner's
  decisions: `release_id` keeps meaning "this exact pressing" (album/edition records show
  the master's main release, so `masters` joined the serving copy); an edition with one
  release left counts as the pressing; labels stay offered in the add flow. A release
  you pick, or one imported from Discogs, is never overridden by identification.

## Claude

- **Questions from the data, not the model** (2026-11-20). There used to be a Claude
  comparison step that wrote disambiguation questions from each candidate's Discogs entry,
  with photo-region crops. Its questions were often about differences that were just
  missing data, or details nobody could check on the record in hand. Computing questions
  from the data means every option maps to real entries. The step and its crops were
  removed.
- **Read once, match locally** (2026-11-20). Claude runs only in the photo phase: box
  detection, then one request that reads every new record's covers. Matching, typed
  runouts and answering questions then cost nothing per run, and the cost per record is
  predictable enough to price plans from.
- **Find records locally, read once at the end** (2026-11-22). Two Claude calls per batch
  used to happen before reading: finding the covers, finding the labels. OpenCV does it
  on the server in ~0.1 s (`segment.py`); on the owner's 15 group photos it matched
  Claude's boxes on 12, and the 3 it got wrong were the 3 it wasn't sure about, which
  fall back to Claude. Reading waits for the batch's last record, so labels photographed
  per record are read with the covers: before, the covers were read on creation and each
  label meant a second read (the owner re-read most records by hand). Requests now
  stream: a 6-record batch with labels asked for max_tokens 22000, which the SDK refuses
  without streaming, and the failure was hidden by the next local match (now kept as
  `read_error`).
- **Dead wax: check against the candidates, on request** (2026-11-22). Read cold, dead
  wax rarely came out right; straightened and shown next to the few runouts Discogs has
  for the pressings still possible, it does: on the owner's centred photos, Can't Slow
  Down's two sides fit one release exactly. So dead wax goes to Claude only when asked,
  as strips plus numbered candidates, transcribed first so an offered string can't fill
  in what isn't legible. Reading in the add flow still never sends it.
- **Haiku first** (2026-11-20). The owner chose `claude-haiku-5-5` for reading, to be
  evaluated on real records; Opus 5.5 is the step up if Haiku struggles. Haiku doesn't
  support server-side refusal fallbacks and rejects a fallback list, hence
  `extract.fallback_params`.
- **AI consent** is required before any photo goes to Anthropic: App Store guideline
  5.1.2(i) requires disclosure and consent for sharing data with a third-party AI, and it's
  good practice on the web.

## Runouts

- **Typed, not photographed** (2026-11-20). Dead wax rarely photographs well enough to
  read, even with side lighting and the contrast-enhanced copy (`DEADWAX_RUNOUT_ENHANCE`,
  still in `extract.py`). Typing with a symbol/stamp palette and suggestions from the
  album's known runouts replaced runout photos. Runout photos and "better runout models"
  (ideas.md medium 1) were tabled, not rejected — see the review for a proposed one-off
  test.
- **Noise tolerance.** People copying etchings swap look-alikes (0/O, 1/I/L, 5/S, 8/B),
  drop or transpose characters, reorder parts and leave things out; Discogs entries are
  just as uneven. The exception is short suffixes: '-1' vs '-2' is a different pressing,
  not a typo, so no edits are tolerated there.
- **Runout signatures from the dump** (2026-11-21). "Better runout models" un-tabled as
  data, not photos: research (`docs/research-runouts-2026-11-21.md`) found no usable
  source beyond Discogs, but the dump's credits and companies already say who cut and
  pressed a record, and their runouts show the marks (RL, KPG, TML, T1, MR △). Learned at
  build time into `runout_marks` / `runout_mark_tokens` (`discogs/signatures.py`); the
  serving copy now keeps cutting/mastering credits. Matching doesn't use them yet: next
  are token roles (side letter, suffix, engineer, plant…) and scoring through credits.
  Measured on the dump: A/B, M/S, X/Y "confusions" are side letters and mono/stereo
  prefixes, not misreadings, so folding B→8 and S→5 can merge real differences.
- **Codes aren't typos** (2026-11-21, step 2). Measured where one-letter differences
  between runouts of the same album sit: nearly all are side, lacquer or plant letters.
  So: 1–2 char codes fold only O/0 and I/L/1 (S/5 there is Santa Maria vs Southern
  Plastics); a changed letter of a 1–2 letter run inside a token ('5129A'/'5129B',
  '681459CP'/'CT') is a different code; different matrix prefixes are different
  matrices (≤ 0.5), but only on the leading letter for prefixes of 3+ letters. A first
  version that treated any prefix change as structural lost pressings to typos inside
  the prefix ('AMLH' typed 'AMH'), so it was narrowed. Checked old vs new on 711 real
  albums (each pressing's own side-A runout scored against every pressing of its
  album): clean top-1 0.635 → 0.636, with one typo 0.646 → 0.647 and wrong-pressing-wins
  1.2% → 1.1%. Small on that test, which mostly exercises easy cases; the target cases
  (side, plant, mono/stereo letters) are a small share of any album. `runouts.roles`
  and `marks.lookup` label tokens for step 3 but don't score yet.
- **Marks count through credits** (2026-11-21, step 3). Many entries credit who cut and
  pressed a record but record only the base matrix. A typed mark the candidate's runouts
  don't show now gains +8 when its credits name that engineer/studio/plant, loses 4–8
  when a decisive credit names another, and −5 outside the mark's years (capped ±12,
  below runouts' 30: second-hand evidence). Tuned on the dump by checking each release's
  own credits against marks really in its runouts: at first 7.4% of plant marks were
  "contradicted" by their own credits — junk marks (bare numbers, '1A', one-letter credit
  spellings like Kees Grijpink's 'C', small studios' words) and "Manufactured By" (often
  the label company). With numbers and suffix-shaped codes never marks, only firm marks
  (unambiguous, ≥25% share, ≥200 releases, not one letter) counting against, only
  decisive credits contradicting, and no era end for marks still in use: plant 0.5%,
  engineer 0.2%, studio 0% false contradictions; credits support the real mark 35–47% of
  the time. On 1,530 sparse-entry readings (true pressing's runout typed, every entry cut
  to its base matrix), top candidates crediting the right plant/cutter went 73% → 95%,
  ties at the top 3.8 → 2.6. New question `mark:<role>` ("which of these plant marks is
  in the runout?"), options from decisive credits with their learned marks.
- **Labels with the covers; runout questions instead of typing** (2026-11-21). Labels
  carry most of what tells pressings apart, so the one add flow now takes the discs'
  labels too (optional), laid out where the covers were and paired by position, and
  reads all four photos in its one request. Tested first on 5 real records' labels shrunk
  to group-photo sizes (`docs/plan-label-flow-2026-11-21.md`): album, label, catno held
  down to ~340 px; fine print and colours go first. The owner chose a size hint over a
  maximum per photo. Runouts are then asked about (pick from the entries' runouts) before
  other questions, with "none of these", undo, at most 3 questions; typing stays optional.
  A split matrix prefix ('STA 743267' read off a small label vs 'ST-A-743267') now agrees
  — only short letter pieces right before the number are joined: joining any adjacent
  tokens made wrong pressings win 3.0% of typo'd readings instead of 1.1%.

## Photos

- **Full-res kept** because crops and extraction need it; **metadata stripped** so no GPS
  leaves the phone in a stored file.
- **Crops never replace originals, and Claude reads originals**, so a bad crop can't hide
  a detail. Box editing is by hand on the phone; suggestions should be tuned on real
  photos.

- **Extras are stored, not read; dead wax takes several photos** (2026-11-22). With the
  add flow ending at the record's level (plan-covers-first, step 3), photos of the dead
  wax, inner sleeves, inserts and posters are kept for refining and never sent to Claude:
  dead wax rarely reads well, the rest doesn't say which pressing it is, and it cuts
  what leaves the server (the privacy page says so). Until now every photo of a record
  was sent on a re-read. Dead wax holds several photos per side (light from different
  angles, each part of the band); typed runouts and questions left the add flow for the
  record page.

## Accounts and privacy

- **Link and code in one email** (Phase 1). An iPhone home-screen app has its own cookies,
  separate from Safari: tapping the link signs in Safari, not the app. The 6-digit code
  works in the app. Sign in with Apple was planned for Phase 2.
- **Only hashes stored** for tokens, codes and sessions; codes are salted per request so a
  stolen copy of the table can't be checked against a precomputed list, and requests
  expire in 15 minutes.
- **Single-user mode stays** (`DEADWAX_AUTH=off`) while accounts are built, so the owner's
  setup keeps working.
- **Email provider** is picked before inviting anyone; codes go to the server log until
  then.
- **Soft deletes** (2026-11-20) so a future sync can pass deletes on instead of bringing
  records back. Discogs `discogs_instance_id`s stay on tombstones so a re-import never
  revives a deleted record.

## Roadmap decisions from ideas.md (2026-11-20)

- Done: "best X of N pressings" summary; one add flow for one or many records; typed
  runouts with a symbol/stamp palette.
- Tabled: runout photos; better runout models; recommendations; comparing with friends.
- Not doing: owner-count weighting (above); Kubernetes (one server is enough).

## Hosting (2026-12-11)

- **Self-hosted at home first**, on a spare Linux laptop behind Tailscale
  (`docs/deploy-laptop.md`). Vercel can't host the API: the 13 GB serving DB, local
  photo files, the identify thread pool that keeps working after a response, and
  minutes-long Claude reads don't fit serverless functions. Filtering the DB further
  saves a few GB at most without hurting matching, so it doesn't change that.
- **Backups mirror photo deletions** (rsync `--delete`): account deletion is a hard delete
  on the privacy page, and a backup that kept the photos would break that. Database dumps
  are kept `BACKUP_KEEP_DAYS` (14) days. The Discogs DB isn't backed up (rebuildable).
- **Read-only sharing is a static page** (2026-12-14, `api/share.py`): the owner's
  collection as plain HTML and cover thumbnails in `data/share/<token>/`, put on the
  internet with `tailscale funnel`; the app stays tailnet-only. No app code runs for
  visitors, so there's nothing to sign in to, change or spend. The unguessable token is
  the only access control ("anyone with the link"); `no-referrer` keeps it from leaking
  through the Discogs links, and the served folder's root is a blank page so it can't
  be listed. It shows public fields only: never values, grades, notes, runouts, group
  photos or originals. It isn't the roadmap's "shared/public collections" (other users'
  collections, with moderation): it's one owner showing their own records.
