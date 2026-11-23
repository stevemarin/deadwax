# Research: Discogs + MusicBrainz, more pressing data, reading dead wax (2026-11-22)

Three questions from the owner, researched while real scans came in:

1. Is there a better way to identify album / edition / pressing using Discogs and
   MusicBrainz together?
2. Is there more data about pressings: from labels, blogs, other databases?
3. How can photos of the dead wax be prepared so they read better, and how can the
   Discogs runout data help read them?

Short answer, in order of value:

- **The best new source is already in our dump**: Discogs' pages for pressing plants,
  plating and mastering companies are expert identification guides (codes, where they
  sit, how they're misread, pressing-ring sizes). 2,021 such companies, CC0.
- **Dead wax reads best when the program knows what to look for**: the back cover's
  catalog number is in the runout 61% of the time, the edition's candidate runouts are
  known, and plants' marks are known. Reading becomes _checking_ — easier for people and
  for models.
- **Unwrapping the dead-wax ring into a straight strip works**, given the label edge as
  the centre; flattening the light makes faint marks readable (synthetic test).
- **MusicBrainz adds little**: it links only 6.5% of Discogs vinyl releases, and where it
  links both sides it agrees with Discogs' albums 97–98% of the time. Not worth wiring in
  beyond the artist sort names already used.

## 1. Discogs and MusicBrainz together

_Measured with MusicBrainz's core dump (2026-11-21) against the Discogs dump
(2026-11-01). Filled in below._

| Measure                                                                      | Result                              |
| ---------------------------------------------------------------------------- | ----------------------------------- |
| Discogs vinyl releases linked from a MusicBrainz release                     | 529,920 of 8.1M (6.5%)              |
| MusicBrainz vinyl releases that link a Discogs release                       | 529,053 of 625,846 (84.5%)          |
| Discogs masters linked from a release group                                  | 352,386 of 2.6M (13.5%)             |
| Discogs vinyl releases with no master                                        | 2.38M; 5.5% linked from MusicBrainz |
| ... grouped by MusicBrainz with another Discogs release (a ready-made album) | 1,224 (0.1% of them)                |
| Release groups with 2+ linked Discogs releases all on one master             | 98.1%                               |
| Masters whose linked releases sit in one release group                       | 97.4%                               |
| Linked pairs where MusicBrainz has a barcode / catalog number Discogs lacks  | 5,941 / 1,210 of 533,435            |

Release-group types of linked vinyl: Album 36%, Single 33%, EP 16%, Album + Compilation 6%,
Album + Live 2%, Album + Soundtrack 1%.

So MusicBrainz mostly mirrors what Discogs already has: where both describe an album
they agree, it fills almost none of Discogs' gaps, and it can't group the releases that
lack a master (idea 1 below: 0.1%). Its album types (idea 2) cover only the ~13% of
masters it links. Verdict: keep MusicBrainz to artist sort names.

### What each is good at

| Need                      | Discogs                                  | MusicBrainz                                                   |
| ------------------------- | ---------------------------------------- | ------------------------------------------------------------- |
| Vinyl pressings, runouts  | 8.1M vinyl releases, 3.57M with runouts  | far fewer vinyl releases; no structured runouts (annotations) |
| Credits: plant, cutter    | rich (`Pressed By`, `Lacquer Cut By`, …) | some (`mastered at`, `pressed at` relationships)              |
| Album grouping            | masters; 29% of vinyl releases have none | release groups, with types (Album / Compilation / Live / …)   |
| Album type                | none                                     | primary + secondary type                                      |
| Artist sort names, person | none (members only)                      | curated (already used: `artist_sort`)                         |
| Plants, studios as places | companies with profiles (no dates)       | places with begin/end dates                                   |
| Licence                   | CC0                                      | CC0 core data; tags, ratings are not                          |

### Ideas, with the measurements that decide them

1. **Album grouping for releases without a master.** Where MusicBrainz puts an orphan
   Discogs release in a release group with other Discogs releases, that group is its
   album.
2. **Album type** to settle "Could be 2 albums" and front-only ambiguity: an original
   album vs a compilation or live album with the same title (in step 0, 40% of front-only
   readings matched more than one album).
3. **Cross-checks**: where both sides link the same pressing, MusicBrainz's barcode,
   catalog number, country and date fill gaps in an incomplete Discogs entry.
4. **Not for pressings**: MusicBrainz has no structured runouts, and far fewer vinyl
   releases. The pressing level stays Discogs.

## 2. More data about pressings

| Source                                                         | What                                                                                                                                                                                                                                                             | Access / licence                                                                                                                  | Use                                             |
| -------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------- |
| **Discogs label profiles** (plants, plating, mastering) — dump | Identification guides: codes, where they're etched, misreads ("stamped P, often very faint… sometimes misread as 'd' as it's at an inverted angle"), pressing-ring diameters, contract numbers per client label ("Capitol contract pressings: 54 in the runout") | **CC0, already in `labels.profile`**: 2,021 companies with vinyl roles, 2.4M characters; 142 mention misreads, 113 pressing rings | Hints in refining; structured facts (see below) |
| MusicBrainz places                                             | Plants and studios with begin/end dates                                                                                                                                                                                                                          | CC0, `place` dump (150 MB)                                                                                                        | Era checks for marks (`marks.credit_points`)    |
| myvinyldiscography "Vinyl companies A–Z"                       | Modern plants' runout grammars: GZ `######X~/Z` ("Z" = galvanoplasty), Optimal `XY#####-ZZ` with a year letter (K = 2020, P = 2025), Memphis `MRP####`, Pallas "P. USA"                                                                                          | Personal Google Site, no licence stated: use as facts, don't copy                                                                 | Hand-written grammars for modern plants         |
| microgroove.jp (Mercury, Blue Note Japan)                      | Label and matrix-number variations by era                                                                                                                                                                                                                        | Copyrighted pages                                                                                                                 | Reference only                                  |
| bsnpubs.com, jazzdisco.org                                     | Label discographies with matrix / session numbers                                                                                                                                                                                                                | Copyrighted                                                                                                                       | Reference only                                  |
| DAHR (UCSB)                                                    | Matrix numbers for historical (mostly 78) recordings, some LPs                                                                                                                                                                                                   | Data on request from the project director                                                                                         | Pre-LP era only; low value                      |
| Wikidata                                                       | Labels; pressing plants barely modelled                                                                                                                                                                                                                          | CC0                                                                                                                               | Low value                                       |
| 45cat / 45worlds, collector blogs, Steve Hoffman forums        | Label variations, first-pressing lore                                                                                                                                                                                                                            | No API; terms forbid scraping or unclear                                                                                          | Reference only                                  |
| runoutfinder.com                                               | Typed runout lookup against the **live Discogs API**, with marketplace prices; no photo reading, symbols can't be searched                                                                                                                                       | Free, Ko-fi                                                                                                                       | Not a source: what users compare us with        |

No label or plant publishes pressing data of its own, as far as the search found.
Everything systematic is crowd-sourced, and Discogs is the deepest; its label profiles
were the overlooked part.

### Turning the profiles into facts

The profiles are free text. A one-time pass at build time could turn each into
structured facts: codes and symbols, where they appear (runout, label, sleeve), years,
which client labels, known misreads, pressing-ring diameter. Two ways:

- **Patterns** (cheap, partial): quoted codes near "runout", "stamped", "etched".
- **Claude, once, at build time** (complete): ~2,000 profiles, ~600k tokens. This would
  be a new kind of Claude use (build-time text, not the user's photos), so it's the
  owner's call; it doesn't touch the rule that matching never calls Claude.

Either way the results feed the existing signature tables (`runout_marks`) with codes
that the statistics can't learn (rare plants, symbols written as words), and give the
refining step plain-language hints ("Pitman's P is faint and often upside down").

## 3. Reading dead wax from photos

### What to expect in a dead wax (measured on the Discogs data)

- **The catalog number's digits are in the runout** in 61% of releases (74% from 1980,
  50% before, when many labels used separate matrix series such as Columbia's XSM / XEM).
  The back cover's catalog number says what to look for.
- **The edition's candidate runouts are known** once covers are read: 76% of vinyl
  releases share their edition (label + catalog number + country) with at most one other
  pressing, so the dead wax usually only has to be _checked against a few strings_, not
  read cold.
- **Per-label formats are weak on their own**: the top 3 shapes of a label's runouts
  cover only 13% of them (formats change by era; editors space and punctuate
  differently). Per plant and era (the profiles, the modern grammars above) is the
  useful level.
- **Marks**: engineers' and plants' marks are already learned (`runout_marks`, 5,535
  marks), with eras.

### Preparing the photo (experiment: `deadwax_try.py`, `deadwax_synth.py`)

A synthetic dead wax (a stamped `ST-A-712285-PR A1`, a stamped `MASTERED BY CAPITOL`, a
hand-etched `RL`; faint relief, light falling off across the disc, a glare streak,
noise, the camera 2° off square) read back with OpenCV:

1. **Find the centre from the label's edge, not the disc's**: the disc's circle was ~70 px
   off; an ellipse fitted to the label edge was within ~3 px and also gives the camera
   tilt (undone with an affine warp).
2. **Unwrap the ring** between the label edge and the lead-out groove (r 0.335–0.43 of
   the disc on a 12" LP) with `cv2.warpPolar`: the text around the label becomes
   straight lines.
3. **Flatten the light**: divide by a heavy blur, then CLAHE. Glare and fall-off go;
   `MASTERED BY CAPITOL`, invisible in the raw strip, becomes readable. (Top-hat and
   difference-of-Gaussians filters did worse: the label edge and glare dominate.)

Caveats: synthetic relief is cleaner than real (scratches, groove sheen, dust), and a
close-up of part of the dead wax shows only an arc of the label edge — the ellipse fit
still works on an arc, but it needs testing on real photos. Noise is amplified by
flattening; a light denoise first would help.

From real-world practice (collector guides, cultural-heritage imaging):

- **Raking light** (a phone torch held low, across the surface) is what makes etching
  visible; several photos with the light from different sides beat one. Combining them
  (per pixel, the most contrasty; or a normal map, as RTI does for inscriptions) brings
  out what each misses.
- **Glare**: a short tilt video, keeping per pixel the median frame, removes moving
  highlights.

### Using the Discogs data to read the photo

1. **Check, don't read.** Show the model (or the person) the unwrapped strip plus the
   edition's candidate runouts and ask which one is there, with "none of these". The
   runout questions already do this for people; the photo beside the question (built in
   step 4) is the human version.
2. **Blind first, then constrained**, to avoid the model "seeing" a candidate that's
   offered: transcribe the strip without candidates, then compare; accept a candidate
   only when the blind reading supports it (`runouts.py` fuzzy matching already scores
   noisy readings).
3. **Where and what to look for**: the catalog number's digits, the plant's code and
   position (profiles), the cutting engineer's mark — as hints in the prompt, and to
   correct look-alikes (`O`/`0` by position in a known format).
4. **Synthetic training data**: 3.57M real runout strings, rendered as stamped and
   hand-etched relief on dead-wax textures with random light and tilt (the synthetic
   test above, scaled up), would train or evaluate a dedicated reader without anyone
   labelling photos. Real labelled photos (refined records with consent) then check it.

## Next steps (proposed)

1. Mine the Discogs plant profiles into hints and codes (patterns first; decide on the
   build-time Claude pass).
2. Test unwrap + flatten on real dead-wax photos from the new add flow (extras), and
   measure what Claude reads from raw vs unwrapped strips, blind and with candidates.
3. MusicBrainz release groups for orphan releases and album types, if section 1's
   numbers hold up.
4. Synthetic dead-wax set from Discogs runouts, as an evaluation set first.

## Sources

- [MusicBrainz database download](https://musicbrainz.readthedocs.io/en/latest/musicbrainz_database/download.html)
- [Discogs: Columbia Records Pressing Plant, Pitman](https://www.discogs.com/label/447694-Columbia-Records-Pressing-Plant-Pitman)
- [Matrix number (Wikipedia)](https://en.wikipedia.org/wiki/Matrix_number)
- [Vinyl companies A–Z (myvinyldiscography)](https://sites.google.com/view/myvinyldiscography/vinyl-research/vinyl-companies-a-z)
- [runoutfinder.com](https://runoutfinder.com/) and its [runout guide](https://runoutfinder.com/guide/how-to-read-vinyl-runout-matrix-codes)
- [Mercury matrix number variations (microgroove.jp)](https://microgroove.jp/mercury/Matrix.shtml)
- [bsnpubs.com label discographies](https://www.bsnpubs.com/new/jazzland.pdf)
- [DAHR data for research](https://victor.library.ucsb.edu/index.php/resources/detail/397)
- [Secrets from the dead-wax](https://pspatialaudio.com/deadwax.htm)
- [RTI for incised inscriptions (CNR preprint)](https://openportal.isti.cnr.it/data/2018/393242/2018_393242.preprint.pdf)
- [RTI on gravestones (Mytum et al.)](https://debs.ac.uk/files/Mytum_et_al_2017-RTI.pdf)
- [Embossed-Text-Reader (OpenCV + Tesseract)](https://github.com/DevashishPrasad/Embossed-Text-Reader)
- [MetaBrainz forum: manufacturing credits](https://community.metabrainz.org/t/manufacturing-credits-depreciated-or-still-in-development/500774)
