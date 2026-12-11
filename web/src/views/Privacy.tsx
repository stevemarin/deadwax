"use client";

import Link from "next/link";

// Fill these in before inviting anyone (docs/ROADMAP.md, Phase 1 legal checklist).
const OPERATOR = "[operator name]";
const CONTACT = "[contact email]";
const HOST = "[hosting provider and region]";
const UPDATED = "20 November 2026";

/**
 * Privacy policy. Describes what the app actually does — keep it in step with the
 * code (accounts.py, store.py, export.py, the AI consent). A draft until reviewed.
 */
export default function Privacy() {
  return (
    <div className="page policy">
      <header className="topbar">
        <Link href="/settings" className="back" aria-label="Back">
          ‹
        </Link>
        <h2>Privacy policy</h2>
      </header>

      <p className="draft small">
        Draft — to be reviewed before Deadwax is offered to anyone else. Bracketed parts are
        placeholders.
      </p>
      <p className="muted small">Last updated {UPDATED}.</p>

      <h2>Who we are</h2>
      <p>
        Deadwax is run by {OPERATOR}. Questions or requests about your data: {CONTACT}.
      </p>

      <h2>What we keep, and why</h2>
      <ul>
        <li>
          <b>Your email address</b> — to sign you in. We send it nothing but sign-in emails.
        </li>
        <li>
          <b>Your collection</b> — the records you add, what they were matched to, and anything you
          enter: notes, ratings, condition grades, prices and values.
        </li>
        <li>
          <b>Your photos</b> — the originals and any crops. Location and other camera metadata are
          removed when a photo is uploaded.
        </li>
        <li>
          <b>Sign-in records</b> — a cookie that keeps you signed in, and on our side a hashed copy
          of it with the device's browser name, so a stolen database can't be used to sign in as
          you.
        </li>
        <li>
          <b>A log of photo readings</b> — for each reading: when, which AI model, how much text it
          processed and what it cost. We use it to understand costs and, later, to count scans for
          plans.
        </li>
      </ul>
      <p>
        No advertising, no tracking or analytics cookies, and we don't sell or share your data with
        anyone except the service providers below.
      </p>

      <h2>Reading your photos with AI</h2>
      <p>
        Only if you agree. When you add records, the photos of their covers and labels are sent to{" "}
        <b>Anthropic</b>, whose AI model Claude reads the printed text — artist, title, labels,
        catalog numbers — once, for the whole batch, after you've taken them all. A label photo is
        sent too if the covers didn't say which album it is, or if you ask for a record's photos to
        be read again. Finding each record in a photo of several happens on our own server; only
        when that isn't sure is the photo sent to Claude to find them. Photos of the dead wax are
        sent only when you tap “Check against Discogs runouts” on a record, straightened into a
        strip, with the runouts Discogs lists for that record. Inner sleeves, inserts and posters
        stay with the record and are never sent. Matching that text with release data, the runouts
        you type and any questions about pressings all happen on our own server. Anthropic processes
        the photos for us under its commercial terms and doesn't use them to train its models. You
        can withdraw your agreement in Settings at any time; barcodes are then read on our own
        server only.
      </p>

      <h2>Your Discogs account</h2>
      <p>
        Only if you connect it. We keep an access key Discogs gives us, encrypted, and use it only
        to read your Discogs collection and wantlist when you import them; Deadwax never changes
        anything on Discogs. Imported records and your wantlist are kept like the rest of your
        collection. Disconnect any time in Settings: the key is deleted straight away.
      </p>

      <h2>Where it's stored</h2>
      <p>
        On our server at {HOST}. Release information comes from the public Discogs data dumps; we
        don't send your collection or photos to Discogs.
      </p>

      <h2>How long we keep it</h2>
      <ul>
        <li>Your collection and photos: until you delete them, or your account.</li>
        <li>
          A deleted record: its photos and contents are removed right away. We keep only its
          identifier and the time it was deleted, so your other devices learn it's gone.
        </li>
        <li>
          Deleting your account removes your email, collection, photos and settings straight away.
          The photo-reading log is kept for our cost records without anything that links it to you.
        </li>
        <li>Sign-in codes: until used or a day after they expire (15 minutes).</li>
        <li>Being signed in: 90 days from when you last used Deadwax on that device.</li>
      </ul>

      <h2>Your choices</h2>
      <ul>
        <li>
          <b>Download</b> everything you've put in (Settings → Download all my data).
        </li>
        <li>
          <b>Delete</b> any record, or your whole account (Settings → Delete account).
        </li>
        <li>
          <b>Withdraw</b> your agreement to AI photo reading (Settings).
        </li>
        <li>
          For anything else — a copy of what we hold, a correction, a question — write to {CONTACT}.
        </li>
      </ul>

      <h2>Children</h2>
      <p>Deadwax isn't meant for children under 16, and we don't knowingly collect their data.</p>

      <h2>Changes</h2>
      <p>
        If this policy changes in a way that matters, we'll tell you in the app before it takes
        effect.
      </p>
    </div>
  );
}
