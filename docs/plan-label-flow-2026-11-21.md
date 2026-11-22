# Plan: covers + labels, one read, runout questions (2026-11-21)

Status: steps 0–3 built 2026-11-21; step 4 (real scans) is next.

One flow, whatever the batch size (1 record or many): fronts → backs → optionally
labels A and labels B → one read → match → questions, runout questions included. Typing
runouts becomes an optional fallback; runout photos stay out.

## Step 0 — label readability (done)

Question: if labels are shot in group photos, are they still readable?

Test: label photos of 5 real records (Kama Sutra, Bearsville, A&M, Atlantic, MCA; both
sides) were cropped and shrunk to the width a label has on a 3024×4032 phone photo, then
read with the app's own `extract_many` (claude-haiku-5-5, one request per size, labels
only) and matched against the full Discogs DB. A disc's label is about a third of its
width, so:

| Photo            | Label width | Album found | Catno | Pressing contenders vs 1 per photo                    |
| ---------------- | ----------- | ----------- | ----- | ----------------------------------------------------- |
| 1 disc per photo | ~1000 px    | 5/5         | 5/5   | (reference)                                           |
| 4 discs (2×2)    | ~500 px     | 5/5         | 5/5   | same for 4/5; Relayer changed (below)                 |
| 6 discs (2×3)    | ~450 px     | 5/5         | 5/5   | same for 4/5; Relayer changed                         |
| 9 discs (3×3)    | ~340 px     | 5/5         | 5/5   | same for 4/5; colours wrong ("black" MCA label), junk |

- Album, label, catalog number, year, stereo, rights society: stable down to 340 px.
- Fine print degrades below ~1000 px: side codes ('KSBS 2016 A'), hyphens in printed
  matrix numbers, track titles (MCA at 340 px: "partly legible"). At 340 px colours drift
  (grey MCA read as black, gold A&M logo as orange) and junk appears ('SD1R122').
- Relayer: the Atlantic label prints its matrix ('ST-A-743267'). At ≤500 px it was read
  'STA 743267', which matched the New Zealand entries (written 'STA 743267') over the US
  ones ('ST-A-743267', now "runout differs: STA"). A matcher weakness as much as a reading
  one: see step 1.
- Cost: ~$0.001 per record for two labels at 1000 px (Haiku), less when smaller.
- Limits: 5 records, one run per size (some differences are run-to-run variation), and
  all source photos were whole-disc shots, so there's no close-up (~3000 px) baseline.

**Decision (owner, 2026-11-21):** no maximum. Accuracy follows pixels per label, not
disc count, so the app measures each label box after detection and gives a hint:
≥ ~900 px nothing; ~400–900 px "catalog number and label read fine; side codes, printed
matrix numbers and track titles may be missed — move closer or use fewer discs";
< ~400 px "label colours and fine print become unreliable". Thresholds are from 5
records: refine them from real scans (step 4).

## Step 1 — matcher: split vs joined tokens

'STA 743267' vs 'ST-A-743267' must agree. In `runouts.candidate_points` a typed token
should also match a concatenation of a candidate's adjacent tokens ('ST'+'A'), and a
candidate token a concatenation of the reading's. Test with the Relayer case and re-run
the step-2 evaluation (old vs new on real albums) to check nothing regresses. Small,
independent of the flow change; do it first.

## Step 2 — capture flow (`web/src/pages/Scan.tsx`, `api/app.py`)

1. Fronts photo → boxes → backs photo → (back boxes): as today, but don't read yet.
2. **Labels A (optional)**: the discs, out of their sleeves, laid out in the same
   relative positions as the covers, side A up, in one photo. Detection (`detect.py`,
   kind "label") boxes each label; you fix boxes as today; the pixel hint (step 0) shows.
3. **Pairing by position**: the photos are framed differently (zoom, offset; discs are
   round, sleeves square), so normalize each set of box centres (translate and scale to
   the same spread) and assign each label to the nearest cover (optimal assignment).
   A missing disc just leaves its record without a label, without shifting the rest.
   Show each pair (cover thumb + label thumb) so a mistake is visible; no confirm step.
4. **Labels B**: flip each disc in place; reuse the A boxes with some margin (a flipped
   disc moves more than a turned-over sleeve).
5. Skip labels at step 2 → straight on. Either way the records are created with their
   photos (`/api/groups/{id}/items` takes the label groups) and read **once**: four
   photos per record, or two.
6. When labels were skipped and the covers weren't enough, the existing "needs_label"
   follow-up (add a label photo, read again) still applies.

Read request size: up to 4 images per record. Keep `extract.BATCH_RECORDS` at 10 (40
images) unless requests get slow; check the per-request image limit in the API docs
before changing it.

`/items/:id/capture` (one record) is the same flow with one record.

## Step 3 — runout questions as the main path (`identify/pressings.py`, UI)

- After matching, runout questions come first among questions when contenders differ by
  runout: `matrix:A`/`matrix:B` (matrix + suffix), then `mark:<role>` and `stamp:` ones.
- Every runout question gets "None of these" and "Can't read it", plus a one-line hint
  (where the dead wax is, tilt it under a light).
- Long option lists (Greatest Hits had 8 side-A options): show the most common few and
  "something else"; consider asking for the suffix only when the base matrix is shared.
- **Answers lower scores instead of removing candidates** (review item 3), or at least
  allow undoing the last answer: people will misread etchings.
- A chosen runout option is saved on the item as a runout (`runouts_json`, source
  "answer"), so the record documents its runout and certainty can say "runout confirmed".
- Stop after ~3 questions, or when what's left is one group (`pressings.groups`).
- Typing a runout stays available from the record page.

## Step 4 — measure on real records

Scan 20–50 of your records with the new flow (the TODO's first item) and record per
record: time to capture, read cost (Settings → Scan costs), verdict, questions asked,
whether the chosen release is right. Compare with a covers-only batch.

## Docs to update when built

CLAUDE.md "One way to add records" and "Claude reads photos once" (still one read, now
of four photos), `docs/decisions.md` dated entry, and the privacy page if what's sent to
Anthropic changes in kind (it doesn't: still the user's record photos).

## Decided (2026-11-21)

1. No maximum discs per photo: a hint from measured label size instead.
2. One flow for any number of records: fronts, backs, then optional labels A and B.
3. Covers and discs are laid out in the same relative positions; labels are paired with
   records by position.
