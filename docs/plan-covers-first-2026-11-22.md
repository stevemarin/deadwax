# Plan: photos in, album out — identify in three levels (2026-11-22)

Status: steps 0–4 built 2026-11-22 (measure; `identify/levels.py`; `api/record_level.py`; add flow; collection and record page). Next: real scans to measure the levels' error rate (see Step 0 results). Owner's decisions: see the end.

## Why

The runout-centred flow asks too much. In the owner's words:

1. some dead wax can't be read, let alone photographed;
2. it isn't clear which runout differences matter and which don't;
3. Discogs is incomplete, so there's often no exact match to find.

All three are about the **pressing**. Covers already find the **album** reliably, and the
back cover usually gets close to the pressing. So adding records becomes "take photos,
get your albums", and the exact pressing becomes an optional refinement the photos are
already there for.

## The three levels

| Level        | What it is                                       | Comes from                                                  |
| ------------ | ------------------------------------------------ | ----------------------------------------------------------- |
| **Album**    | Artist + album (the Discogs master)              | front cover                                                 |
| **Edition**  | Label + catalog number + country within an album | back cover (catno, label, barcode, address); labels if shot |
| **Pressing** | The exact Discogs release                        | runouts, label details; the refine step                     |

Measured on the serving DB (2026-11-22, 5.7M vinyl releases with a master): label +
catalog number + country leaves a release **alone in its edition 50% of the time, with at
most one other 76%**, and 10+ only 2.4% (long-lived catalog numbers like Abbey Road's
PCS 7088). So a correct back-cover reading usually gets you to the edition or straight to
the pressing, with no dead wax. Caveats: the back cover doesn't always say the country,
and 29% of vinyl releases have no master (see "Albums without a master").

## The flow (`/add`, one flow for 1 record or many)

1. **Covers (required)**: fronts photo → boxes → backs photo, single or group, as today.
2. **Labels (optional)**: side A photo, side B photo, single or group, paired by position
   (as built in plan-label-flow). Read in the same request as the covers: they help
   the edition (catno on the label, label design, rights society) and cost ~$0.001.
3. **Extras (optional, per record)**: one or several photos each of dead wax A/B,
   inner sleeves, inserts, posters, gatefold. **Stored, not read**: dead wax rarely
   reads well and the rest doesn't help find the album. They wait for refining (and,
   with consent, could later become a dead-wax dataset; see "Later").
4. **Done**: records upload, are read once and identified locally in the background,
   and land in the collection at whatever level the photos support. **No questions, no
   picking a release, no runouts** in this path.

Extras can also be added from the record page any time.

## What identification records

The matcher stays as it is (two-pass scoring, contenders, `pressings.groups`). What's new
is turning its result into a level, applying it automatically, and annotating what's
unresolved:

- **Album** when the contenders share a master (today's verdicts `confident` and
  `pressing` already know this). Sets `master_id`, artist, title, original year.
- **Edition** when the contenders also share label + normalized catno + country. Sets
  label, catno, country.
- **Pressing** when one release (or one `pressings.groups` group, since those are the
  same pressing entered more than once) is left. Sets `release_id`. That's what a perfect
  match is.
- Nothing found → stays to identify, as today.

Anything short of a pressing gets an **annotation** saved on the item, in plain words, from
the data already computed (funnel, groups, `next_question`'s best split):

> Edition: Warner Bros. BS 2567, US. 4 possible pressings; they differ by plant (Pitman,
> Winchester) and the runout suffix. Not in Discogs? Your runouts (none yet) would say.

Nothing more happens until the user chooses to refine.

## Refining (record page)

Today's identification panel moves here, starting from the stored result (no new read):

- The edition's candidate pressings, with what differs.
- The runout questions, **shown next to the user's own dead-wax photos** (zoomable), so
  they read from the photo instead of the vinyl under a lamp; "None of these" and
  "Can't read it" stay; undo stays.
- Typed runouts, and the existing per-record reading of a newly added label photo.
- **"Not in Discogs"**: keep the edition and annotate the record with the user's
  runouts, instead of forcing the closest release. Discogs being incomplete becomes a
  normal outcome.

## Data model (`items`, both SQLite and Postgres)

- `level TEXT`: `album | edition | pressing | NULL`.
- `edition_json TEXT`: `{label, catno, country, release_ids}` (the edition's candidates).
- `annotation TEXT`: the one-paragraph "what's unresolved" above.
- `release_id` is set **only at pressing level**. Album and edition records still need
  display data (tracks, year, artist sort): take them from the master's main release.
  That needs the `masters` table (vinyl masters only) in `thin.KEEP`, or a
  `main_release_id` column. **Decide in step 2.**
- `status` stays (`draft` = no level yet). `match_confidence`/`match_basis` still describe
  how a pressing was chosen.
- Backfill: existing records with a chosen release → `pressing`; drafts with a stored
  identification → level computed from it locally (no Claude); imported from Discogs →
  `pressing`, still "to check".

## Albums without a master (29% of vinyl releases)

Usually single-pressing obscurities. Album level falls back to the release itself as a
one-release album (artist + title from the release); edition and pressing follow from the
same candidates. Step 0: with front + back they reach the pressing 96% of the time (they
are usually alone), so no special case is needed.

## Steps

0. **Measure** (done; results below).
1. **Levels** (`identify/levels.py`): candidates + assessment → level, edition key,
   annotation. Pure functions with tests on the fixture releases. **A printed country
   ("Made in England", "Printed in U.S.A.") filters the contenders to that country**
   when any of them match: the matcher gives country only 3 points, under the 15-point
   contender window, so today it never splits editions (step 0).
2. **Item model**: columns, auto-apply after background identify, display data for
   album/edition records, backfill. `make test-pg` (store SQL changes).
3. **Add flow** (`pages/Scan.tsx`): covers → optional labels → per-record extras → done.
   Remove the questions/choose-a-release step from the batch's end; the per-record step
   becomes "extras". `/items/:id/capture` stays the same flow for one record.
4. **Collection and record page**: level badge on rows; filters "Album / Edition /
   Pressing / To identify"; the annotation on the record page; Refine section with the
   dead-wax photos beside the questions. The report shows each record's level.
5. **Docs**: CLAUDE.md ("One way to add records", "Runout questions first" becomes
   refine-only, the three levels), `docs/decisions.md`, privacy page if extras are ever
   sent anywhere (they aren't in this plan).

## Step 0 results (2026-11-22)

1,500 random vinyl releases from the serving DB, each matched with the real matcher
(`match.match`) against a simulated reading of its covers built from its own Discogs
data: front = artist + title; back adds label, catalog number, track titles, barcode
(when Discogs has one) and mono/stereo; "+ country" adds the country. Level as defined
above (contenders = within 15 points of the best).

| Covers                 | Pressing | Edition | Album only | Nothing |
| ---------------------- | -------- | ------- | ---------- | ------- |
| Front only             | 32.5%    | 7.5%    | 20.1%      | 40.0%   |
| Front + back           | 60.9%    | 18.9%   | 16.7%      | 3.5%    |
| Front + back + country | 61.0%    | 19.2%   | 16.5%      | 3.3%    |

- **Front + back reaches at least the album 97% of the time, the edition 80%, the
  pressing 61%.** Releases with a master (993): pressing 43%, edition 29%, album only
  25%. Without a master (507): pressing 96%. Before 1980: pressing 54%, album only 23%;
  1980 and later: pressing 65% (barcodes).
- **Front only isn't enough**: 40% match nothing decisively (titles shared with singles,
  compilations, other albums). The back cover is what makes this work: keep it required.
- **Country is what splits album-only results** (300 more releases with a master: of 77
  album-only results, the country differed among contenders in 64, label in 27, catno in
  18). **Filtering contenders by the printed country turned 61 of those 77 into a single
  edition**: edition-or-better goes from ~72% to ~92% for releases with a master. Hence the
  country rule in step 1 (the reading already asks for country "from 'Made in ...' etc.",
  `extract.py`).
- **Wrong at the claimed level: 0% everywhere, because the readings are perfect** (catalog
  number exactly as Discogs writes it, complete track list). This is the ceiling. Real
  error rates come from real scans (step 4 of plan-label-flow / the first batches with this
  flow): record per record the level claimed and whether it was right.

Scripts: `eval_levels.py`, `eval_split.py` (session scratch; rerun from the plan if needed).

## Later (not in this plan)

1. **Runout variants per album from the Discogs data**: parse every runout into fields
   (matrix, cut/lacquer, stamper, plant, engineer, other) with `runouts.roles` and the
   signature tables; per album, a table of known variants ("side A cuts 1–3; plants
   Pitman, Winchester (W), Olympic (O); RL on cut 1 only") shown as a short "what to look
   for" guide in Refine. Answers "what matters" and shows how much Discogs is missing.
2. **Dead-wax capture**: raking light (torch flat to the surface), a short tilt video
   instead of one photo; measure what the current models read from those before any
   custom model.
3. **A dead-wax dataset and model**: only with labelled photos from refining (user's
   photo + the runout they confirmed), with explicit consent. Discogs images are
   neither in the dump nor CC0.

## Decided (owner, 2026-11-22)

1. Album/edition records take display data from the master's main release (`masters`
   goes into the serving DB); `release_id` keeps meaning "this exact pressing".
2. An edition with one release left counts as the pressing; the annotation says it rests
   on the covers only.
3. Labels are offered in the add flow after the backs, skippable.
