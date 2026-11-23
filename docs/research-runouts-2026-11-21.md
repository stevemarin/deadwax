# Research: runout sources, signatures and error models (2026-11-21)

Question: are there runout sources other than Discogs, and how can noisy typed runouts be
matched to pressings better (engineer signatures, engineers' genres, what a runout can
contain, likely reading errors)? Measured on the 2026-11-01 dump; the mining scripts were
one-offs, and step 1 below turns the useful part into a build step.

## Sources

| Source                                                                    | Coverage                                  | Usable?                                     |
| ------------------------------------------------------------------------- | ----------------------------------------- | ------------------------------------------- |
| Discogs dump                                                              | 3.57M vinyl releases with runouts         | Yes, CC0. Nothing else comes close.         |
| 45cat / 45worlds                                                          | matrix fields, mostly singles             | No dump or license; scraping only.          |
| Per-artist/label discographies (Pink Floyd Archives, ZappaFrenzy, LJC, …) | deep but narrow                           | Copyrighted prose; use to check results.    |
| Plant-code lists (Discogs forum, ZappaFrenzy, LJC)                        | US/UK plants                              | Check results against them; don't import.   |
| Our own users' confirmed matches                                          | grows with use                            | Best long-term source of the error model.   |

The dump holds most of the wanted knowledge in tables the matcher doesn't use yet.

## Engineer signatures (questions 1 and 2)

- `release_extraartists` has ~500k "Lacquer Cut By" credits; 75% carry an ANV, which
  Discogs editors set to the name as written in the runout: Bob Ludwig `RL`, Kevin Gray
  `KPG`, Rudy Van Gelder `RVG`, Heino Leja `HL`, John Dent `Jonz`.
- Tokens far more common on an engineer's releases than on vinyl overall (share ≥ 8%,
  lift ≥ 8×) recover a signature for 2,253 of 2,497 engineers with 40+ vinyl credits:
  Ludwig RL 31% / MASTERDISK 29%; Porky `PORKY PRIME CUT` 93%; Gray KPG 85%; Sax and Reese
  TML; Brian Gardner ❀; Tom Coyne ¢; Ted Jensen TJ; Howie Weinberg HW.
- Genres and decades come with it: Van Gelder 84% jazz, 1950s–70s; Geovanni 99% reggae;
  Gray mostly 2010s+ (KPG on a record ≈ a reissue).
- Single-letter signatures collide (`S` = Karl Schick and Gerhard Schulze; `C`, `K`, `F`):
  they need country/era context.
- Company and artist profiles (2,636 + 1,205 mention runouts/matrices/etching) describe
  marks and misreadings in prose: Harry Moss "HTM … may look like HrM"; Greg Calbi's ⚾;
  Stan Ricker's `SR/2` on both sides (missing on one side = someone else cut it).

Plants mined the same way agree with the hand-made lists: Terre Haute `T`/`T1`/`TI`,
Pitman `P`, Santa Maria `S`, Monarch `MR △`, RCA Indianapolis `I`, Scranton `IAM`,
Specialty `SRC`, Customatrix `O`, Pirates Press, MPO, Damont, Optimal (`A1`/`B1`).

## What a runout can contain (question 3)

A runout is a set of roles, not a bag of tokens: matrix body, side letter, lacquer
suffix, mastering house, engineer, plant, stamper/mother code, free text. Giving typed
tokens a role means:

- a typed `RL` supports a candidate whose _credits_ say Bob Ludwig even when its runouts
  are sparse, and counts against one crediting another cutter; `T1` matches "Pressed By
  … Terre Haute" in `release_companies` the same way;
- an engineer's or plant's active years bound the era (originals vs reissues);
- questions can be asked by role ("STERLING, MASTERDISK, or neither?").

## Reading errors (question 4)

Near-identical tokens within one master (45k masters sampled) show:

- real look-alikes: 1/I, 0/O, 5/S, 2/Z, I/L, T1/TI; adjacent digit swaps are the most
  common transposition; 8/B and 6/G are rare in typed Discogs data (they may still
  matter when reading photos);
- the biggest "confusions" are not errors: A/B, M/S, X/Y are side letters and mono/stereo
  prefixes fused to the matrix. Folding B→8 and S→5 (`normalize._CONFUSABLE`) can merge
  real differences (Santa Maria `S` vs Southern Plastics `5`);
- Discogs values carry descriptions ("ANVIL SYMBOL", "MASTERED BY CAPITOL", "MADE IN
  GERMANY"), and 167k entries are "Variant 1/2" (several runouts valid for one release);
- the description says stamped vs etched; stamped text is reliable, hand-etched is
  where the noise is.

Log (typed, confirmed Discogs runout) pairs whenever a user picks a release: that's the
error model for real users and reading conditions.

## Runout photos

The established method for faint engravings is multi-light imaging (RTI): fixed camera,
light moved between shots; a phone version is a few shots or a short video with the
light moving, combined. More important: a photo doesn't need open OCR. Once covers narrow
things to a group, the task is "which of these few known strings is this, and what
differs?", which is much easier. That's a Claude call after matching, against "matching
never calls Claude": the owner's decision, and the input to the review's Opus test.

## Plan

1. Build-time signature table (engineers and plants: tokens, ANVs, years, genres) in the
   serving DB, plus the cutting/mastering credits it's derived from. No Claude, no live
   data.
2. Roles for typed tokens; stop folding side letters and mono/stereo prefixes.
3. Score and ask questions through credits/companies via those roles.
4. Log typed-vs-confirmed runout pairs.

Optional: one offline Claude pass to structure the prose profiles (new Claude use; the
model is the owner's call).

## Other Sources

- Discogs forum, Runout Symbols & Plant Codes: <https://www.discogs.com/forum/thread/707868>
- ZappaFrenzy, Pressing Plants: <https://www.home.zappafrenzy.com/pressing_plants/>
- London Jazz Collector, US Pressing Plants:
  <https://londonjazzcollector.wordpress.com/trivia/us-pressing-plants/>
- Pink Floyd Archives, Secrets of the Matrix: <http://pinkfloydarchives.com/Discog/US/LP/RDI.htm>
- Steve Hoffman forums, pressing plant initials:
  <https://forums.stevehoffman.tv/threads/who-wants-to-compile-a-list-of-pressing-plant-initials.37991/>
- Discogs guidelines, Barcodes & Identifiers:
  <https://support.discogs.com/hc/articles/360005054893-Database-Guidelines-5-Barcodes-Identifiers>
- Historic England, Multi-light imaging:
  <https://live.historicengland.org.uk/images-books/publications/multi-light-imaging-heritage-applications/heag069-multi-light-imaging>
- Mobile RTI (Ca' Foscari):
  <https://arca.unive.it/retrieve/ea894df1-71e2-4004-8807-14d078dba3d3/VISART___Mobile_RTI.pdf>
