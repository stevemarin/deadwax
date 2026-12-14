# Roadmap: from personal app to a product

Goal: sell this as a pressing identifier for collectors. Launch on the web first, then on the
App Store. The moat is the part we already have: identifying the exact pressing from runouts,
label details and pressing details, with one-question disambiguation. Competitors stop at
barcodes and cover art, which can't tell pressings apart and don't work before ~1980.

Decisions behind this plan (2026-11-20):

- **Web first, then App Store.** Multi-user accounts and billing go on the web app first, and
  real users test it. The Capacitor iOS shell comes after, built on a Mac.
- **No market prices.** Users can enter a purchase price or value for each record. "Rarity" is
  worked out from the dump only (for example how many pressings exist, or whether it's an
  earliest pressing). No price feed, no Discogs marketplace data.
- **Discogs OAuth is allowed for import only.** It reads the user's own wantlist and collection
  (release ids) on their behalf. Every other lookup still resolves against the dump. Matching
  never calls the live API.
- **Audio fingerprinting is deferred** to "later ideas".
- Unchanged: the full CC0 dump, two databases, runout-first matching, and Claude Haiku for
  reading photos (the model is the owner's call). Matching and pressing questions run on
  the Discogs data with no model call.

Reasons and history: `docs/decisions.md`. Review of this plan and the code:
`docs/review-2026-11-20.md`.

---

## Phase 0: single user, on this machine — built 2026-11-20, not yet validated

Usability work that doesn't need accounts. All of it is built, but as of 2026-11-20 it has
been used on 2 records, with no Claude calls logged and no identifications verified.
**This is the next step, ahead of any Phase 1 work:**

1. Scan 50–100 of the owner's records (group photos, typed runouts) and note every miss.
2. Build an evaluation harness: a labelled set (record → known release id) and a script
   reporting top-1 / top-5 accuracy and questions needed. Re-run it whenever scoring
   thresholds change.
3. Check that covers cut out of group photos are sharp enough to read catalog numbers and
   small print (review item 4).
4. Read the median/p95 cost per record off Settings → Scan costs before setting prices.
5. Decide whether runout photos come back (one-off test below).

- **Capture modes.**
  - _Quick_: covers, plus a label photo when the covers weren't enough, plus typed
    runouts. If the verdict is `confident`, stop there.
  - _Full_ for records worth documenting (all sides, inner sleeve, gatefold, inserts).
  - If Quick capture ends in pressing/ambiguous, answer the questions or add more photos.
- **Batch queue.** Take photos for many records back to back. Extraction and matching run in
  the background, and a list shows each record's status. Queued captures survive going offline:
  they're held in IndexedDB and uploaded when the connection returns. Keep the existing rule:
  don't navigate between `/add` and `/items/:id/capture` mid-upload.
- **Typed runouts per side** (A/B, C–F for multi-disc sets), with a symbol/stamp palette,
  suggestions from the album's known runouts, and noise-tolerant matching. Replaced runout
  photos (2026-11-20). _(built)_
- **Runout photos — tabled, one test pending.** Typing every record's dead wax is real
  friction and changes the pitch from "photograph it" to "photograph it and type". Before
  shelving photos for good: side-lit runout photos of ~20 records, read by Opus 5.5 (and
  with `DEADWAX_RUNOUT_ENHANCE=1`), compared with typing. If it reads well enough, runout
  photos could become the differentiator; the model choice stays the owner's.
- **Cropping.** Suggested by the extraction call, adjustable by hand; originals kept;
  collection thumbnails and the report use the crop. _(built)_
- **Several records in one photo.** Claude finds each sleeve/label; you fix the boxes;
  each becomes a draft record to finish with its runouts. _(built)_
- **Read once, match locally** (2026-11-20). Claude reads each batch's fronts + backs in one
  request when they're photographed (a label photo only when the covers had no text);
  identifying, typed runouts (noisy-tolerant, with suggestions) and questions about
  pressings all run on the Discogs data. Replaced the Claude comparison step and its
  photo-region crops. _(built)_
- **User-entered value.** Add purchase price, purchase date and current value (all optional,
  the user's own numbers), plus condition grades (media/sleeve, Goldmine scale).
- **Collection report (PDF).** Lists each record with its pressing, certainty and basis,
  condition, and runout/label photos, plus the user's values and a total. Call it a
  "documentation report", never "certified" or "appraisal".
- **Measure cost per scan.** Log tokens and dollars for each Claude call (group detection,
  reading, label re-reads). Report the median and p95 per record for Quick and Full capture.
  Subscription and scan-pack prices are set from these numbers, not from guesses.
  _(built; no data yet)_
- **About screen.** "Release data from the Discogs data dumps (CC0)." Plus a non-affiliation
  line.

### Decisions from ideas.md (2026-11-20)

- Done: "best X of N pressings" summary with what narrowed it; one add flow for one or many
  records (covers first, then each record's label and runouts); typed runouts with a
  symbol/stamp palette.
- Tabled: runout _photos_ (typing replaces them); better runout models (medium 1);
  recommendations and comparing with friends (big 1–2).
- Not doing: "how many people own it" weighting (live API only, and it would favour common
  pressings over the rare ones people want identified); Kubernetes (one server is enough).

## Phase 1: multi-user web product

This is the largest phase. Today's app assumes a single user everywhere.

Progress (2026-11-20): **step 1 done** — accounts and per-user records (behind
`DEADWAX_AUTH`). **Step 2 done** — the collection runs on Postgres (`DEADWAX_DATABASE_URL`;
SQLite still works for one user / tests; `make pg-migrate` copies an existing collection;
`make test-pg` runs the suite on Postgres). **Step 3 done** — AI consent (asked before the
first scan, withdrawable), privacy policy page (draft: operator name, contact and host are
placeholders), data export (zip: CSV + JSON + photos), account deletion, expired sign-in
cleanup. **Step 4 built** — Discogs import: connect (OAuth), collection + wantlist import,
"To check" audit of imported records, wantlist matches on records. Needs a registered Discogs
app (`DISCOGS_CONSUMER_KEY/SECRET`) to use for real, and the Discogs API Terms of Use read
by a human (their site refuses automated reads). Next, after Phase 0 is validated: the
"before inviting anyone" list below, then billing, then R2.
Decided: Postgres in Docker for dev; email link + code now, Sign in with Apple in Phase 2;
email provider chosen before inviting anyone (log only until then); single-user mode
stays available behind a setting while accounts are built.

### Before inviting anyone (from the 2026-11-20 review)

- **Per-user cap on Claude calls**, counted on the server. Reading again and group
  detection can be repeated without limit today. Needed whether or not billing exists;
  billing's scan counter builds on it.
- **One process, or atomic job claims.** Background identify jobs live in an in-process
  thread pool and resume on restart; two processes would run the same job twice.
- **Host and region chosen** (the privacy policy and the email sending domain need them),
  serving the thinned Discogs DB; measure matching speed there with a cold cache.
- **Backups** of the collection DB, photos and `data/secret.key`; code on a private remote.
- **Outside testers**: a handful of collectors using the question flow before billing.
- **Results show ties as ties** rather than defaulting to the earliest pressing, and the
  certainty says so (review item 2).

### Accounts and tenancy

- Auth: email link + code now. Sign in with Apple in Phase 2, if needed: App Store
  guideline 4.8 applies when an app offers third-party or social login, and email-only
  sign-in may not trigger it. Check the current wording before building it.
- Store the collection per user in **Postgres** (`user_id` on every row): many users writing
  at once, managed backups, and it's the sync target in Phase 2 (see "Storage model" below).
  It stays separate from the Discogs DB, which remains read-only SQLite.
- Account deletion in the app: it deletes the collection, photos and the Anthropic-bound data
  trail. Apple requires this.
- Data export (CSV + photos zip) for every user, free tier included.

### Storage model (decided 2026-11-20)

Where the main copy of a collection lives changes between phases:

- **Phase 1 (web): the server holds the main copy, in Postgres.** The browser keeps a copy in
  IndexedDB for offline browsing and the capture queue. The web app can't hold the only copy:
  Safari can wipe a site's storage after 7 days without a visit unless it's added to the
  home screen.
- **Phase 2 (iOS): the phone holds the main copy, in native SQLite.** It works fully offline.
  - **Free tier:** data stays on the phone only. It costs us almost nothing to store, but
    scans still go through the server.
  - **Paid "cloud backup and sync":** the phone's SQLite syncs with the same Postgres
    database through **PowerSync** (built for Postgres ↔ device SQLite; ElectricSQL is the
    alternative). This covers multi-device use and restoring on a new phone. Don't write
    sync by hand.
  - **Web users** keep reading and writing Postgres directly.
- **Identification always goes through the server**, so photos reach the server and Anthropic
  in every tier, and scan limits are counted there. Keeping data on the device helps with
  offline use and storage costs, but it doesn't make identification private. Say so in the
  privacy policy.

What's already in place to make sync possible:

- Ids are random text (not auto-numbered), so devices can create records independently.
- Every record has `updated_at`.
- Deletes are soft: `deleted_at` on items and photos (added 2026-11-20), so a sync can pass a
  delete on instead of bringing the record back.

Still needed before sync:

- An updated-at marker per photo, if photo rows ever become editable.
- A rule for clearing out old tombstones once every device has synced.
- Conflict policy: last write wins per field is enough for one person's collection.

| Data                            | Phase 1 (web)                                                                     | Phase 2 (iOS)                                |
| ------------------------------- | --------------------------------------------------------------------------------- | -------------------------------------------- |
| Discogs DB (47 GB today, grows) | Server, NVMe, read-only. Plan for ~150 GB disk so two months fit during the swap. | Same. Never on the device.                   |
| Collection rows                 | Postgres (main copy) + IndexedDB cache                                            | Device SQLite (main copy) + Postgres if paid |
| Photos: full-res                | Cloudflare R2 (no egress fees)                                                    | Device; R2 if paid                           |
| Photos: thumbnails + crops      | R2 + device cache                                                                 | Device; R2 if paid                           |
| Capture queue                   | Device until uploaded                                                             | Device until uploaded                        |

Tiers differ by **what gets backed up and synced, and how much is kept** (see Monetization).

### Privacy and AI consent

- Before the first scan, show a consent screen: photos are sent to Anthropic for analysis.
  Apple guideline 5.1.2(i) requires this disclosure and consent for sharing data with a
  third-party AI. Good practice on the web as well.
- Privacy policy: what's stored, where, how long it's kept, the processors (Anthropic, R2,
  host, payments).
- Photos stay private by default. If public sharing is ever added, Apple's user-generated
  content rules apply (report and block, moderation).

### Discogs import (OAuth)

- The user connects Discogs and we read their **collection** and **wantlist** release ids.
  Titles, tracks and identifiers are then resolved from the dump. No ongoing sync and no
  marketplace data. Respect the authenticated rate limit (~60 req/min) and keep one request
  in flight per user.
- Read the Discogs API terms before launch: attribution wording, restrictions on commercial
  use, and what may be stored.
- **Audit mode.** Imported collection items start as `unverified`. The app prompts the user to
  photograph each one's runout and confirms or corrects the pressing they picked on Discogs.
- **Wantlist check.** When a scanned record's master is on the wantlist, show it: "on your
  wantlist", "wantlist has the 1968 pressing; this is the 1974 repress".
- Later, optional: write confirmed pressings back to the user's Discogs collection (OAuth,
  user-initiated).

### Billing and metering

- Stripe on the web. A scan counter per user enforces the plan's limits on the server, so the
  client can't bypass them.
- An entitlements table that both Stripe and Apple (Phase 2) write to, so one account works on
  both platforms.

## Phase 2: iOS app (on a Mac)

Development continues here until this phase. Everything above is platform-neutral. Move to the
Mac with `git clone`, and keep the backend on its server.

- Capacitor wrapper around `web/`, plus native features so it passes guideline **4.2**
  (minimum functionality, not a "web wrapper"):
  - a native camera with torch control (lighting the dead wax while typing runouts), plus a
    **live** contrast/edge filter for runouts if the runout-photo test brings photos back
    (a camera-preview plugin or a small custom Swift plugin);
  - haptics, native share sheet;
  - native SQLite as the main copy, with PowerSync to Postgres for paid users (see
    "Storage model").
- StoreKit in-app purchases: subscriptions + consumable scan packs (RevenueCat or StoreKit 2
  directly), writing to the same entitlements table. US users can also be linked out to web
  purchase (allowed since the 2025 ruling). Check the current rules for other countries at the
  time.
- Privacy manifest, `NSCameraUsageDescription`, App Store privacy labels (photos → Anthropic).
- Store screenshots must not show copyrighted album covers. Use public-domain, mock or
  permissioned sleeves.
- Builds: Xcode on the Mac. GitHub Actions macOS runners or Codemagic can handle TestFlight
  uploads later. Before that, a Mac is mainly needed for device debugging (Safari Web
  Inspector) and the camera plugin.
- Apple Small Business Program (15% instead of 30%). Enroll before the first sale.

## Monetization (prices are placeholders until Phase 0 cost data exists)

| Tier           | Placeholder price | Includes                                                                                                                                                                                                       |
| -------------- | ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Free           | $0                | Manual search, barcode scan, a small number of AI scans to try. Web: collection up to N records, thumbnails + crops kept (full-res deleted after identification). iOS: data stays on the device, no cloud copy |
| Collector      | ~$4/mo or ~$30/yr | Monthly AI scan allowance, cloud backup + sync across devices (full-res photos kept), reports, Discogs import + audit, wantlist check                                                                          |
| Scan packs     | ~$5 / ~$9         | One-off credits that don't expire (record fairs, inherited boxes)                                                                                                                                              |
| Dealer (later) | ~$15/mo           | High-volume batch scanning, CSV export for listings, multiple users                                                                                                                                            |

The allowance must cover the p95 cost per record (its share of group detection and the
batch reading, plus any label re-read), plus Apple's/Stripe's cut, with margin to spare.

## Competitors (check before launch, these change)

- **Discogs app:** official data, barcode scan, picking the pressing by hand.
- **Cover/barcode scanner apps** (e.g. VinylAI-type apps): fast, but can't tell pressings that
  share a cover apart.
- **CLZ Music:** a mature cataloguer with manual pressing selection, sold as a subscription.
- **Discogs API clients** (e.g. Discographic): nicer UI over Discogs, no identification.

Positioning: "which pressing do I have, and the proof". Results show the deciding detail
(runout token, label address) and the certainty, not just a match. When pressings can't be
told apart, say so: never present the earliest (most valuable) pressing as the answer to a
tie.

## Legal checklist

- Discogs dump data: CC0, so commercial use is fine. Attribute anyway (About screen).
- Name: don't use "Discogs" in the app name or icon (trademark, and App Store guideline 5.2).
  Include a non-affiliation statement in the store listing and the app.
- Discogs API (import only): follow its terms, including its attribution requirement.
- Anthropic: commercial API terms. Disclose Anthropic as a processor, and get consent (above).
- Terms of service + privacy policy before any paying user. Reports carry a disclaimer that
  the values are user-entered.
- User photos are the users' own content. Don't use them for anything else (marketing,
  training) without explicit opt-in.

## Later ideas

- **Audio fingerprint fallback** (ACRCloud / AcoustID): for records with no usable sleeve,
  label or runout. It finds the recording, not the pressing, and AcoustID → MusicBrainz →
  Discogs needs a mapping. Commercial use is paid.
- iPad layout; Mac via Catalyst or the web app.
- Dealer features: bulk grading help, listing export.
- Shared/public collections (brings the user-generated content rules with it). Today the
  owner of a self-hosted server can publish a static read-only page of their own
  collection (`make share`, docs/deploy-laptop.md); that isn't this.
